"""
工业 MACC 多智能体演示域的 API Schema。

该模块刻意保持与既有 RAG 平台解耦：它模拟岗位 JD 中要求的
「设备接入 → 数据总线 → 知识库/RAG → Agent 工作流 → 工单/大屏」完整业务链路。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ======================== 设备 / 数据总线 ========================
class DeviceBase(BaseModel):
    """工业设备基础信息。"""

    name: str = Field(..., min_length=1, description="设备名称")
    type: str = Field(..., description="设备类型，如 cnc/robot/compressor")
    line: str = Field(..., description="所属产线")
    location: str = Field("", description="安装位置")
    status: str = Field("online", description="online/warning/critical/offline")
    health: float = Field(95.0, ge=0, le=100, description="健康度 0~100")
    firmware: str = Field("v1.0.0", description="固件版本")
    mqtt_topic: str = Field("", description="MQTT 遥测 Topic")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="扩展元数据")


class DeviceCreate(DeviceBase):
    """创建设备请求。"""


class DeviceUpdate(BaseModel):
    """更新设备请求（局部字段）。"""

    name: Optional[str] = Field(None, min_length=1)
    type: Optional[str] = None
    line: Optional[str] = None
    location: Optional[str] = None
    status: Optional[str] = None
    health: Optional[float] = Field(None, ge=0, le=100)
    firmware: Optional[str] = None
    mqtt_topic: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class Device(DeviceBase):
    """设备响应。"""

    id: str
    created_at: float
    updated_at: float


class TelemetryInput(BaseModel):
    """单条遥测上报。"""

    metric: str = Field(..., description="指标名，如 temperature/vibration/power")
    value: float = Field(..., description="指标值")
    unit: str = Field("", description="单位")
    topic: str = Field("", description="上报 Topic；为空时按设备默认 Topic 生成")
    created_at: Optional[float] = Field(None, description="采集时间戳，为空取服务端当前时间")


class TelemetryPoint(TelemetryInput):
    """遥测点响应。"""

    id: int
    device_id: str


class MqttPublishRequest(BaseModel):
    """MQTT 发布请求。Demo 默认写入内置模拟总线，配置 broker 后同步真实发布。"""

    topic: str = Field(..., min_length=1)
    payload: Dict[str, Any] = Field(default_factory=dict)
    retain: bool = False


class MqttStatus(BaseModel):
    """MQTT 桥接状态。"""

    enabled: bool
    connected: bool
    mode: str = Field(..., description="simulated/real/disabled")
    host: str
    port: int
    topic_prefix: str
    last_error: str = ""


class HttpReportRequest(BaseModel):
    """第三方系统通过标准 REST 向数据总线报数的请求。"""

    source: str = Field(..., description="来源系统，如 MES/SCADA/ERP")
    payload: Dict[str, Any] = Field(default_factory=dict)


class BusEvent(BaseModel):
    """数据总线事件。"""

    id: int
    level: str
    source: str
    message: str
    payload: Dict[str, Any]
    created_at: float


# ======================== 工单 ========================
class WorkOrderBase(BaseModel):
    """工单基础信息。"""

    title: str = Field(..., min_length=1)
    device_id: Optional[str] = None
    type: str = Field("maintenance", description="maintenance/inspection/optimization")
    priority: str = Field("medium", description="low/medium/high/urgent")
    status: str = Field("open", description="open/in_progress/done/cancelled")
    assignee: str = Field("未分配")
    description: str = ""


class WorkOrderCreate(WorkOrderBase):
    """创建工单请求。"""


class WorkOrderUpdate(BaseModel):
    """局部更新工单请求。"""

    title: Optional[str] = Field(None, min_length=1)
    device_id: Optional[str] = None
    type: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    assignee: Optional[str] = None
    description: Optional[str] = None


class WorkOrder(WorkOrderBase):
    """工单响应。"""

    id: str
    created_at: float
    updated_at: float


# ======================== 知识库 / RAG ========================
class KnowledgeDocBase(BaseModel):
    """工业知识条目。"""

    title: str = Field(..., min_length=1)
    category: str = Field("sop", description="sop/case/spec/alert")
    content: str = Field(..., min_length=1)
    tags: List[str] = Field(default_factory=list)


class KnowledgeDocCreate(KnowledgeDocBase):
    """创建知识条目请求。"""


class KnowledgeDocUpdate(BaseModel):
    """局部更新知识条目请求。"""

    title: Optional[str] = Field(None, min_length=1)
    category: Optional[str] = None
    content: Optional[str] = Field(None, min_length=1)
    tags: Optional[List[str]] = None


class KnowledgeDoc(KnowledgeDocBase):
    """知识条目响应。"""

    id: str
    indexed: bool
    vector_backend: str
    created_at: float
    updated_at: float


class KnowledgeHit(BaseModel):
    """RAG 命中片段。"""

    doc_id: str
    title: str
    category: str
    content: str
    score: float
    backend: str


class RagQueryRequest(BaseModel):
    """工业知识库 RAG 查询请求。"""

    query: str = Field(..., min_length=1)
    top_k: int = Field(3, ge=1, le=10)
    backend: Optional[str] = Field(None, description="auto/numpy/chroma/milvus，空则使用默认")
    prompt_template: Optional[str] = Field(
        None,
        description="可调试的提示词模板，支持 {{query}} 与 {{context}} 占位符",
    )
    use_real_llm: bool = Field(True, description="密钥可用时调用真实 LLM；未配置或调用失败自动离线兜底")


class RagQueryResponse(BaseModel):
    """RAG 查询响应，包含 prompt 注入细节，便于面试演示调试过程。"""

    query: str
    answer: str
    prompt: str
    hits: List[KnowledgeHit]
    backend: str
    fallback_used: bool
    llm_mode: str = Field(..., description="real_llm 或 offline_mock")


class VectorBackendStatus(BaseModel):
    """向量库后端状态。"""

    requested: str
    active: str
    available: Dict[str, bool]
    indexed_count: int
    note: str


# ======================== MACC / Agent 工作流 ========================
class WorkflowNode(BaseModel):
    """工作流节点定义。"""

    id: str = Field(..., min_length=1)
    type: str = Field(..., description="trigger/retrieve/llm/condition/action/http/mqtt/end")
    name: str = Field(..., min_length=1)
    config: Dict[str, Any] = Field(default_factory=dict)


class WorkflowEdge(BaseModel):
    """工作流边定义；condition 非空时按分支值路由。"""

    source: str
    target: str
    condition: Optional[str] = None


class ScenarioBase(BaseModel):
    """MACC 场景定义。"""

    name: str = Field(..., min_length=1)
    description: str = ""
    trigger_type: str = Field("manual", description="manual/mqtt/schedule/http")
    enabled: bool = True
    nodes: List[WorkflowNode] = Field(default_factory=list)
    edges: List[WorkflowEdge] = Field(default_factory=list)
    config: Dict[str, Any] = Field(default_factory=dict)


class ScenarioCreate(ScenarioBase):
    """创建场景请求。"""


class ScenarioUpdate(BaseModel):
    """局部更新场景请求。"""

    name: Optional[str] = Field(None, min_length=1)
    description: Optional[str] = None
    trigger_type: Optional[str] = None
    enabled: Optional[bool] = None
    nodes: Optional[List[WorkflowNode]] = None
    edges: Optional[List[WorkflowEdge]] = None
    config: Optional[Dict[str, Any]] = None


class Scenario(ScenarioBase):
    """场景响应。"""

    id: str
    created_at: float
    updated_at: float


class ScenarioRunRequest(BaseModel):
    """场景运行请求。"""

    input: Dict[str, Any] = Field(default_factory=dict, description="业务输入/告警上下文")
    vector_backend: Optional[str] = Field(None, description="覆盖默认向量后端")


class NodeTrace(BaseModel):
    """单个节点执行轨迹。"""

    node_id: str
    node_name: str
    node_type: str
    status: str
    input: Dict[str, Any] = Field(default_factory=dict)
    output: Dict[str, Any] = Field(default_factory=dict)
    duration_ms: float = 0.0


class ScenarioRun(BaseModel):
    """场景运行记录。"""

    id: str
    scenario_id: str
    scenario_name: str = ""
    status: str
    input: Dict[str, Any]
    output: Dict[str, Any]
    trace: List[NodeTrace]
    started_at: float
    finished_at: float


class CapabilityItem(BaseModel):
    """岗位能力映射项。"""

    area: str
    requirement: str
    implementation: str
    proof_endpoint: str
