"""
工业 MACC 多智能体演示 API。

覆盖岗位 JD 的完整链路：
设备 CRUD → MQTT/REST 数据接入 → 向量知识库/RAG → LangGraph 场景编排 → 工单闭环 → 大屏聚合。
"""

from __future__ import annotations

import asyncio
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.industrial.schemas import (
    BusEvent,
    CapabilityItem,
    Device,
    DeviceCreate,
    DeviceUpdate,
    HttpReportRequest,
    KnowledgeDoc,
    KnowledgeDocCreate,
    KnowledgeDocUpdate,
    MqttPublishRequest,
    MqttStatus,
    RagQueryRequest,
    RagQueryResponse,
    Scenario,
    ScenarioCreate,
    ScenarioRun,
    ScenarioRunRequest,
    ScenarioUpdate,
    TelemetryInput,
    TelemetryPoint,
    VectorBackendStatus,
    WorkOrder,
    WorkOrderCreate,
    WorkOrderUpdate,
)
from app.models.schemas import OkResponse
from app.services.container import Container, get_container

router = APIRouter(prefix="/api/industrial", tags=["industrial-macc"])


def _not_found(message: str) -> HTTPException:
    """构造 404 异常。"""
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=message)


# ======================== 能力映射 / 大屏 ========================
@router.get("/capabilities", response_model=List[CapabilityItem], summary="岗位技术栈能力映射")
async def capabilities(container: Container = Depends(get_container)) -> List[dict]:
    """返回 JD 要求 → Demo 实现 → 可验证端点 的完整映射。"""
    return container.industrial.capabilities()


@router.get("/overview", summary="工业数据管控大屏聚合数据")
async def overview(container: Container = Depends(get_container)) -> dict:
    """返回大屏卡片、趋势、产线、告警、设备、工单、事件与桥接状态。"""
    return await asyncio.to_thread(container.industrial.overview)


@router.get("/events", response_model=List[BusEvent], summary="数据总线事件")
async def list_events(
    limit: int = Query(50, ge=1, le=200),
    container: Container = Depends(get_container),
) -> List[dict]:
    """列出 MQTT/REST/Agent/规则引擎产生的数据总线事件。"""
    return container.industrial_store.list_events(limit)


# ======================== 设备 CRUD / 遥测 ========================
@router.get("/devices", response_model=List[Device], summary="列出工业设备")
async def list_devices(container: Container = Depends(get_container)) -> List[dict]:
    """设备台账列表。"""
    return container.industrial_store.list_devices()


@router.post("/devices", response_model=Device, status_code=status.HTTP_201_CREATED, summary="创建设备")
async def create_device(req: DeviceCreate, container: Container = Depends(get_container)) -> dict:
    """新增设备并自动分配 MQTT Topic。"""
    return container.industrial.create_device(req.model_dump())


@router.get("/devices/{device_id}", response_model=Device, summary="设备详情")
async def get_device(device_id: str, container: Container = Depends(get_container)) -> dict:
    """按 ID 查询设备。"""
    device = container.industrial_store.get_device(device_id)
    if not device:
        raise _not_found("设备不存在")
    return device


@router.put("/devices/{device_id}", response_model=Device, summary="更新设备")
async def update_device(
    device_id: str,
    req: DeviceUpdate,
    container: Container = Depends(get_container),
) -> dict:
    """局部更新设备台账。"""
    device = container.industrial_store.update_device(device_id, req.model_dump(exclude_unset=True))
    if not device:
        raise _not_found("设备不存在")
    return device


@router.delete("/devices/{device_id}", response_model=OkResponse, summary="删除设备")
async def delete_device(device_id: str, container: Container = Depends(get_container)) -> OkResponse:
    """删除设备及遥测历史。"""
    if not container.industrial_store.delete_device(device_id):
        raise _not_found("设备不存在")
    return OkResponse(message="设备已删除")


@router.get("/devices/{device_id}/telemetry", response_model=List[TelemetryPoint], summary="设备遥测历史")
async def device_telemetry(
    device_id: str,
    metric: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    container: Container = Depends(get_container),
) -> List[dict]:
    """查询设备遥测历史。"""
    if not container.industrial_store.get_device(device_id):
        raise _not_found("设备不存在")
    return container.industrial_store.list_telemetry(device_id=device_id, metric=metric, limit=limit)


@router.post("/devices/{device_id}/telemetry", response_model=TelemetryPoint, status_code=status.HTTP_201_CREATED, summary="上报设备遥测")
async def add_telemetry(
    device_id: str,
    req: TelemetryInput,
    container: Container = Depends(get_container),
) -> dict:
    """通过 REST 直接上报遥测（会触发轻量规则告警）。"""
    if not container.industrial_store.get_device(device_id):
        raise _not_found("设备不存在")
    return container.industrial.add_telemetry(device_id, req.model_dump())


# ======================== MQTT / REST 数据总线 ========================
@router.get("/mqtt/status", response_model=MqttStatus, summary="MQTT 桥接状态")
async def mqtt_status(container: Container = Depends(get_container)) -> dict:
    """返回真实 broker 或内置模拟总线状态。"""
    return container.mqtt_bridge.status()


@router.post("/mqtt/publish", summary="发布 MQTT 消息")
async def mqtt_publish(req: MqttPublishRequest, container: Container = Depends(get_container)) -> dict:
    """发布 MQTT/模拟总线消息。"""
    return container.mqtt_bridge.publish(req.topic, req.payload, retain=req.retain)


@router.post("/mqtt/simulate", summary="生成一轮模拟遥测")
async def mqtt_simulate(container: Container = Depends(get_container)) -> dict:
    """演示数据总线上报：生成遥测、更新设备状态并驱动大屏。"""
    return await asyncio.to_thread(container.mqtt_bridge.simulate_tick)


@router.post("/integrations/http-report", summary="标准 REST 数据上报")
async def http_report(req: HttpReportRequest, container: Container = Depends(get_container)) -> dict:
    """第三方 MES/SCADA 通过 REST 向数据总线报数。"""
    return container.mqtt_bridge.ingest_http_report(req.source, req.payload)


# ======================== 工单 CRUD ========================
@router.get("/work-orders", response_model=List[WorkOrder], summary="工单列表")
async def list_work_orders(container: Container = Depends(get_container)) -> List[dict]:
    """列出工单。"""
    return container.industrial_store.list_work_orders()


@router.post("/work-orders", response_model=WorkOrder, status_code=status.HTTP_201_CREATED, summary="创建工单")
async def create_work_order(req: WorkOrderCreate, container: Container = Depends(get_container)) -> dict:
    """创建工单。"""
    return container.industrial_store.create_work_order(req.model_dump())


@router.get("/work-orders/{order_id}", response_model=WorkOrder, summary="工单详情")
async def get_work_order(order_id: str, container: Container = Depends(get_container)) -> dict:
    """查询工单详情。"""
    order = container.industrial_store.get_work_order(order_id)
    if not order:
        raise _not_found("工单不存在")
    return order


@router.put("/work-orders/{order_id}", response_model=WorkOrder, summary="更新工单")
async def update_work_order(
    order_id: str,
    req: WorkOrderUpdate,
    container: Container = Depends(get_container),
) -> dict:
    """局部更新工单状态/责任人/优先级等。"""
    order = container.industrial_store.update_work_order(order_id, req.model_dump(exclude_unset=True))
    if not order:
        raise _not_found("工单不存在")
    return order


@router.delete("/work-orders/{order_id}", response_model=OkResponse, summary="删除工单")
async def delete_work_order(order_id: str, container: Container = Depends(get_container)) -> OkResponse:
    """删除工单。"""
    if not container.industrial_store.delete_work_order(order_id):
        raise _not_found("工单不存在")
    return OkResponse(message="工单已删除")


# ======================== 工业知识库 / 向量库 / RAG ========================
@router.get("/vector-status", response_model=VectorBackendStatus, summary="向量后端状态")
async def vector_status(container: Container = Depends(get_container)) -> dict:
    """返回 numpy/Chroma/Milvus 可用性、当前后端与索引数量。"""
    return container.industrial_vectors.status()


@router.get("/knowledge-docs", response_model=List[KnowledgeDoc], summary="工业知识列表")
async def list_knowledge_docs(container: Container = Depends(get_container)) -> List[dict]:
    """列出工业知识条目。"""
    return container.industrial_store.list_knowledge_docs()


@router.post("/knowledge-docs", response_model=KnowledgeDoc, status_code=status.HTTP_201_CREATED, summary="创建工业知识")
async def create_knowledge_doc(req: KnowledgeDocCreate, container: Container = Depends(get_container)) -> dict:
    """创建知识条目并立即写入向量库。"""
    return await asyncio.to_thread(container.industrial.create_knowledge_doc, req.model_dump())


@router.post("/knowledge-docs/reindex", summary="重建工业知识索引")
async def reindex_knowledge(container: Container = Depends(get_container)) -> dict:
    """全量重建 Chroma/Milvus/numpy 向量索引。"""
    return await asyncio.to_thread(container.industrial.reindex_knowledge)


@router.get("/knowledge-docs/{doc_id}", response_model=KnowledgeDoc, summary="工业知识详情")
async def get_knowledge_doc(doc_id: str, container: Container = Depends(get_container)) -> dict:
    """查询知识条目。"""
    doc = container.industrial_store.get_knowledge_doc(doc_id)
    if not doc:
        raise _not_found("知识条目不存在")
    return doc


@router.put("/knowledge-docs/{doc_id}", response_model=KnowledgeDoc, summary="更新工业知识")
async def update_knowledge_doc(
    doc_id: str,
    req: KnowledgeDocUpdate,
    container: Container = Depends(get_container),
) -> dict:
    """更新知识条目并同步重建对应向量。"""
    doc = await asyncio.to_thread(
        container.industrial.update_knowledge_doc,
        doc_id,
        req.model_dump(exclude_unset=True),
    )
    if not doc:
        raise _not_found("知识条目不存在")
    return doc


@router.delete("/knowledge-docs/{doc_id}", response_model=OkResponse, summary="删除工业知识")
async def delete_knowledge_doc(doc_id: str, container: Container = Depends(get_container)) -> OkResponse:
    """删除知识条目及其向量。"""
    if not container.industrial.delete_knowledge_doc(doc_id):
        raise _not_found("知识条目不存在")
    return OkResponse(message="知识条目已删除")


@router.post("/rag/query", response_model=RagQueryResponse, summary="工业 RAG 检索与 Prompt 调试")
async def rag_query(req: RagQueryRequest, container: Container = Depends(get_container)) -> dict:
    """执行检索增强查询，返回命中片段、注入 prompt、向量后端和降级标记。"""
    return await asyncio.to_thread(
        container.industrial.rag_query,
        query=req.query,
        top_k=req.top_k,
        backend=req.backend,
        prompt_template=req.prompt_template,
        use_real_llm=req.use_real_llm,
    )


# ======================== MACC 场景 / 工作流 ========================
@router.get("/scenarios", response_model=List[Scenario], summary="MACC 场景列表")
async def list_scenarios(container: Container = Depends(get_container)) -> List[dict]:
    """列出 Agent 场景编排。"""
    return container.industrial_store.list_scenarios()


@router.post("/scenarios", response_model=Scenario, status_code=status.HTTP_201_CREATED, summary="创建 MACC 场景")
async def create_scenario(req: ScenarioCreate, container: Container = Depends(get_container)) -> dict:
    """创建数据库驱动的节点/边场景。"""
    return container.industrial_store.create_scenario(req.model_dump())


@router.get("/scenarios/{scenario_id}", response_model=Scenario, summary="MACC 场景详情")
async def get_scenario(scenario_id: str, container: Container = Depends(get_container)) -> dict:
    """查询场景编排详情。"""
    scenario = container.industrial_store.get_scenario(scenario_id)
    if not scenario:
        raise _not_found("场景不存在")
    return scenario


@router.put("/scenarios/{scenario_id}", response_model=Scenario, summary="更新 MACC 场景")
async def update_scenario(
    scenario_id: str,
    req: ScenarioUpdate,
    container: Container = Depends(get_container),
) -> dict:
    """局部更新场景编排。"""
    scenario = container.industrial_store.update_scenario(scenario_id, req.model_dump(exclude_unset=True))
    if not scenario:
        raise _not_found("场景不存在")
    return scenario


@router.delete("/scenarios/{scenario_id}", response_model=OkResponse, summary="删除 MACC 场景")
async def delete_scenario(scenario_id: str, container: Container = Depends(get_container)) -> OkResponse:
    """删除场景。"""
    if not container.industrial_store.delete_scenario(scenario_id):
        raise _not_found("场景不存在")
    return OkResponse(message="场景已删除")


@router.post("/scenarios/{scenario_id}/run", response_model=ScenarioRun, summary="运行 MACC 场景")
async def run_scenario(
    scenario_id: str,
    req: ScenarioRunRequest,
    container: Container = Depends(get_container),
) -> dict:
    """编译并运行 LangGraph 场景，返回逐节点执行轨迹。"""
    try:
        input_data = dict(req.input)
        if req.vector_backend:
            input_data["vector_backend"] = req.vector_backend
        return await asyncio.to_thread(container.industrial.run_scenario, scenario_id, input_data)
    except KeyError as exc:
        raise _not_found(str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/runs", response_model=List[ScenarioRun], summary="场景运行记录")
async def list_runs(
    limit: int = Query(30, ge=1, le=100),
    container: Container = Depends(get_container),
) -> List[dict]:
    """列出最近运行记录。"""
    return container.industrial_store.list_runs(limit)


@router.get("/runs/{run_id}", response_model=ScenarioRun, summary="场景运行详情")
async def get_run(run_id: str, container: Container = Depends(get_container)) -> dict:
    """查询单次运行的节点级轨迹与输出。"""
    run = container.industrial_store.get_run(run_id)
    if not run:
        raise _not_found("运行记录不存在")
    return run
