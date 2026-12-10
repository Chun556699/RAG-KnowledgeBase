"""
MACC 风格 Agent 工作流编排引擎。

使用真实 LangGraph StateGraph 将「状态、节点、边、条件路由」显式建模，
同时为每个节点保留工业业务语义：知识检索、提示词注入、风险评估、工单动作、
HTTP 回调、MQTT 下发。节点配置来自数据库，体现低代码场景编排与工程执行层的分离。
"""

from __future__ import annotations

import ipaddress
import operator
import re
import socket
import time
from collections import defaultdict
from typing import Annotated, Any, Callable, Dict, List, Optional, TypedDict
from urllib.parse import urlparse

import httpx
from langgraph.graph import END, StateGraph

from app.industrial.store import IndustrialStore
from app.industrial.vector import VectorStoreRouter
from app.utils.logger import get_logger

logger = get_logger(__name__)


class WorkflowState(TypedDict, total=False):
    """LangGraph 共享状态。"""

    input: Dict[str, Any]
    context: Dict[str, Any]
    output: Dict[str, Any]
    trace: Annotated[List[Dict[str, Any]], operator.add]
    branch: str


def _deep_get(data: Dict[str, Any], path: str, default: Any = None) -> Any:
    """按 dotted path 读取嵌套字段，如 input.device_id / context.risk.score。"""
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def render_template(template: str, state: WorkflowState) -> str:
    """
    渲染轻量模板占位符。

    支持：
    - {{query}} / {{context}} 快捷变量；
    - {{input.xxx}} / {{context.xxx}} 嵌套变量。
    """
    context = state.get("context", {})
    input_data = state.get("input", {})
    query = str(input_data.get("query") or input_data.get("alarm") or input_data.get("message") or "")
    replacements = {
        "query": query,
        "context": str(context.get("context_text", "")),
    }

    def repl(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        if key in replacements:
            return replacements[key]
        if key.startswith("input."):
            return str(_deep_get(input_data, key[6:], ""))
        if key.startswith("context."):
            return str(_deep_get(context, key[8:], ""))
        return ""

    return re.sub(r"\{\{\s*([^}]+)\s*\}\}", repl, template)


def _validate_http_callback_url(url: str, *, allow_private: bool) -> None:
    """校验真实 HTTP 回调地址，默认阻断 SSRF 常见的环回/内网目标。"""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("HTTP 回调必须使用合法的 http/https URL")
    if allow_private:
        return

    hostname = parsed.hostname.strip("[]")
    try:
        addresses = {ipaddress.ip_address(hostname)}
    except ValueError:
        try:
            infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"HTTP 回调主机无法解析: {hostname}") from exc
        addresses = {ipaddress.ip_address(info[4][0]) for info in infos}

    if not addresses:
        raise ValueError(f"HTTP 回调主机无法解析: {hostname}")
    for address in addresses:
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise ValueError("HTTP 回调目标位于环回/内网/保留地址，默认已阻断；确需内网联调请显式开启配置")


class WorkflowEngine:
    """MACC 场景执行引擎。"""

    def __init__(
        self,
        *,
        store: IndustrialStore,
        vector_store: VectorStoreRouter,
        mqtt_publish: Callable[[str, Dict[str, Any]], Dict[str, Any]],
        llm_complete: Optional[Callable[[str], str]] = None,
        llm_ready: Optional[Callable[[], bool]] = None,
        sync_vector_backend: Optional[Callable[[Optional[str]], None]] = None,
        allow_private_callback_urls: bool = False,
    ) -> None:
        """
        Args:
            store: 工业演示存储层。
            vector_store: 向量检索路由器。
            mqtt_publish: MQTT/模拟总线发布回调。
            llm_complete: 可选真实 LLM 同步调用回调；为空或失败时使用离线确定性生成。
            llm_ready: 可选真实 LLM 凭据可用性检测，避免无密钥时每条链路都产生无效调用。
            sync_vector_backend: 检索前按需同步指定向量后端的回调，保证切换 Chroma/Milvus 不返回空结果。
            allow_private_callback_urls: 是否显式允许真实 HTTP 回调访问环回/内网地址；默认禁止以降低 SSRF 风险。
        """
        self.store = store
        self.vector_store = vector_store
        self.mqtt_publish = mqtt_publish
        self.llm_complete = llm_complete
        self.llm_ready = llm_ready or (lambda: True)
        self.sync_vector_backend = sync_vector_backend
        self.allow_private_callback_urls = allow_private_callback_urls

    # ------------------------------------------------------------------
    # 节点执行
    # ------------------------------------------------------------------
    def _execute_typed_node(self, node: Dict[str, Any], state: WorkflowState) -> Dict[str, Any]:
        """按节点类型执行工业业务逻辑。"""
        node_type = node.get("type", "transform")
        config = node.get("config", {}) or {}
        context = dict(state.get("context", {}))
        input_data = state.get("input", {})

        if node_type == "trigger":
            payload = {
                "trigger_type": config.get("trigger_type", "manual"),
                "received_keys": sorted(input_data.keys()),
            }
            context["trigger"] = payload
            return {"context": context, "node_output": payload}

        if node_type == "retrieve":
            query_template = config.get("query_template") or "{{query}}"
            query = render_template(query_template, state) or str(input_data.get("query") or input_data.get("alarm") or "设备异常")
            top_k = int(config.get("top_k", 3))
            requested_backend = config.get("backend") or input_data.get("vector_backend")
            if self.sync_vector_backend:
                self.sync_vector_backend(requested_backend)
            hits, backend, fallback = self.vector_store.search(
                query,
                top_k=top_k,
                backend_name=requested_backend,
            )
            context_text = "\n\n".join(
                f"[{idx}] {hit['title']}（相关度 {hit['score']:.2f}）\n{hit['content']}"
                for idx, hit in enumerate(hits, 1)
            )
            context["retrieved"] = hits
            context["context_text"] = context_text
            payload = {
                "query": query,
                "hit_count": len(hits),
                "backend": backend,
                "fallback_used": fallback,
            }
            return {"context": context, "node_output": payload}

        if node_type == "llm":
            default_template = (
                "你是工业智能体诊断专家。请基于知识库内容回答。\n"
                "问题：{{query}}\n\n知识库上下文：\n{{context}}\n\n"
                "输入告警：{{input.alarm}}\n指标：{{input.metric}}={{input.value}}\n"
                "请输出：原因、风险、处置步骤、是否需要工单。"
            )
            prompt = render_template(config.get("prompt_template") or default_template, state)
            answer = ""
            llm_mode = "offline_mock"
            if config.get("use_real_llm") and self.llm_complete and self.llm_ready():
                try:
                    answer = self.llm_complete(prompt)
                    llm_mode = "real_llm"
                except Exception as exc:  # noqa: BLE001 - 密钥/网络失败时离线兜底
                    logger.warning("工作流真实 LLM 调用失败，使用离线生成: %s", exc)
            if not answer:
                answer = self._offline_reasoner(state, prompt)
                llm_mode = "offline_mock"
            context["prompt"] = prompt
            context["answer"] = answer
            return {
                "context": context,
                "node_output": {"llm_mode": llm_mode, "prompt_chars": len(prompt), "answer": answer},
            }

        if node_type == "condition":
            field = config.get("field", "input.value")
            operator_name = config.get("operator", "gte")
            expected = config.get("value", 0)
            actual = self._resolve_value(field, state)
            passed = self._compare(actual, operator_name, expected)
            branch = str(config.get("true_branch", "high") if passed else config.get("false_branch", "normal"))
            risk_score = self._risk_score(actual, expected)
            context["risk"] = {
                "field": field,
                "actual": actual,
                "expected": expected,
                "operator": operator_name,
                "passed": passed,
                "score": risk_score,
                "level": branch,
            }
            return {
                "context": context,
                "branch": branch,
                "node_output": {"branch": branch, "actual": actual, "expected": expected, "risk_score": risk_score},
            }

        if node_type == "action":
            action_type = config.get("action", "notify")
            payload: Dict[str, Any]
            if action_type == "create_work_order":
                title = render_template(
                    config.get("title") or "智能体诊断：{{input.device_name}} 需要处置",
                    state,
                )
                description = render_template(
                    config.get("description") or str(context.get("answer", "")),
                    state,
                )
                order = self.store.create_work_order(
                    {
                        "title": title,
                        "device_id": input_data.get("device_id"),
                        "type": config.get("type", "maintenance"),
                        "priority": config.get("priority", "high"),
                        "status": "open",
                        "assignee": config.get("assignee", "智能运维组"),
                        "description": description[:4000],
                    }
                )
                context["work_order"] = order
                payload = {"action": action_type, "work_order_id": order["id"], "priority": order["priority"]}
            elif action_type == "update_device_status":
                device_id = str(config.get("device_id") or input_data.get("device_id") or "")
                status = str(config.get("status") or "warning")
                device = self.store.update_device(device_id, {"status": status}) if device_id else None
                payload = {"action": action_type, "device_id": device_id, "updated": bool(device), "status": status}
            else:
                message = render_template(
                    config.get("message") or "场景触发：{{input.device_name}} {{input.alarm}}",
                    state,
                )
                event = self.store.log_event(
                    level=config.get("level", "warning"),
                    source="macc-agent",
                    message=message,
                    payload={"input": input_data, "risk": context.get("risk", {})},
                )
                context["notification"] = event
                payload = {"action": "notify", "event_id": event["id"], "message": message}
            return {"context": context, "node_output": payload}

        if node_type == "http":
            url = str(config.get("url", ""))
            method = str(config.get("method", "POST")).upper()
            body = {
                "input": input_data,
                "answer": context.get("answer", ""),
                "risk": context.get("risk", {}),
                "scenario_node": node.get("name"),
            }
            if not url or config.get("mock", True):
                payload = {"mocked": True, "method": method, "url": url or "未配置", "body_preview_keys": sorted(body.keys())}
            else:
                timeout = float(config.get("timeout", 5))
                _validate_http_callback_url(url, allow_private=self.allow_private_callback_urls)
                with httpx.Client(timeout=timeout, follow_redirects=False) as client:
                    resp = client.request(method, url, json=body)
                payload = {"mocked": False, "status_code": resp.status_code, "response_preview": resp.text[:500]}
            context["http_callback"] = payload
            return {"context": context, "node_output": payload}

        if node_type == "mqtt":
            topic = render_template(config.get("topic") or "factory/control/{{input.device_id}}", state)
            message = {
                "command": config.get("command", "inspect"),
                "device_id": input_data.get("device_id"),
                "risk": context.get("risk", {}),
                "run_context": {"answer_preview": str(context.get("answer", ""))[:300]},
            }
            result = self.mqtt_publish(topic, message)
            context["mqtt_result"] = result
            return {"context": context, "node_output": {"topic": topic, "result": result}}

        if node_type == "transform":
            key = config.get("key", "transformed")
            template = config.get("template") or "{{query}}"
            context[key] = render_template(template, state)
            return {"context": context, "node_output": {"key": key, "value": context[key]}}

        if node_type == "end":
            output = dict(state.get("output", {}))
            output.update(
                {
                    "answer": context.get("answer", ""),
                    "risk": context.get("risk", {}),
                    "work_order": context.get("work_order"),
                    "notification": context.get("notification"),
                    "http_callback": context.get("http_callback"),
                    "mqtt_result": context.get("mqtt_result"),
                    "retrieval_count": len(context.get("retrieved", [])),
                }
            )
            return {"context": context, "output": output, "node_output": {"finalized": True}}

        # 未识别类型不中断流程，显式记录，便于低代码编排排错。
        payload = {"warning": f"未知节点类型 {node_type}，已跳过"}
        return {"context": context, "node_output": payload}

    def _execute_node(self, node: Dict[str, Any], state: WorkflowState) -> WorkflowState:
        """执行节点并写入统一轨迹。"""
        started = time.perf_counter()
        input_snapshot = {
            "input": state.get("input", {}),
            "context_keys": sorted((state.get("context") or {}).keys()),
        }
        try:
            result = self._execute_typed_node(node, state)
            status = "success"
            node_output = result.pop("node_output", {})
        except Exception as exc:  # noqa: BLE001 - 节点失败不能拖垮整个编排，记录后继续/终止由状态决定
            logger.exception("工作流节点执行失败: %s", node.get("id"))
            result = {"context": state.get("context", {})}
            status = "failed"
            node_output = {"error": str(exc)}
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        trace_item = {
            "node_id": node.get("id", "unknown"),
            "node_name": node.get("name", node.get("id", "未命名节点")),
            "node_type": node.get("type", "unknown"),
            "status": status,
            "input": input_snapshot,
            "output": node_output,
            "duration_ms": duration_ms,
        }
        result["trace"] = [trace_item]
        return result  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # 图构建与运行
    # ------------------------------------------------------------------
    def run(
        self,
        scenario: Dict[str, Any],
        input_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        运行场景。

        Returns:
            dict: {status, output, trace}
        """
        nodes = scenario.get("nodes", [])
        edges = scenario.get("edges", [])
        if not nodes:
            return {"status": "failed", "output": {"error": "场景未配置节点"}, "trace": []}

        initial: WorkflowState = {
            "input": input_data,
            "context": {},
            "output": {},
            "trace": [],
            "branch": "default",
        }
        try:
            graph = self._compile_graph(nodes, edges)
            final_state = graph.invoke(initial)
        except Exception as exc:  # noqa: BLE001
            # 图编译/图执行失败时不能退化为“按列表全量执行”：那会绕过条件分支，
            # 并可能重复已经完成的工单、MQTT、HTTP 等副作用动作。
            logger.warning("LangGraph 动态编译/执行失败: %s", exc)
            return {
                "status": "failed",
                "output": {"error": f"LangGraph 动态编译/执行失败: {exc}"},
                "trace": [
                    {
                        "node_id": "__graph__",
                        "node_name": "LangGraph 编译/执行",
                        "node_type": "graph",
                        "status": "failed",
                        "input": {"node_count": len(nodes), "edge_count": len(edges)},
                        "output": {"error": str(exc)},
                        "duration_ms": 0.0,
                    }
                ],
            }

        trace = list(final_state.get("trace", []))
        status = "success" if trace and all(t.get("status") == "success" for t in trace) else "failed"
        return {
            "status": status,
            "output": dict(final_state.get("output", {})),
            "trace": trace,
        }

    def _compile_graph(self, nodes: List[Dict[str, Any]], edges: List[Dict[str, Any]]):
        """将数据库中的节点/边配置编译为真实 LangGraph。"""
        graph = StateGraph(WorkflowState)
        node_ids = []
        for node in nodes:
            node_id = str(node["id"])
            node_ids.append(node_id)
            graph.add_node(node_id, lambda state, n=node: self._execute_node(n, state))

        entry = self._entry_node(nodes)
        graph.set_entry_point(entry)

        if not edges:
            for idx, node_id in enumerate(node_ids[:-1]):
                graph.add_edge(node_id, node_ids[idx + 1])
            graph.add_edge(node_ids[-1], END)
            return graph.compile()

        outgoing: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for edge in edges:
            outgoing[str(edge["source"])].append(edge)

        for node_id in node_ids:
            node_edges = outgoing.get(node_id, [])
            if not node_edges:
                graph.add_edge(node_id, END)
                continue
            if any(edge.get("condition") for edge in node_edges):
                default_target = next(
                    (str(edge["target"]) for edge in node_edges if not edge.get("condition")),
                    END,
                )
                mapping = {
                    str(edge.get("condition") or "default"): str(edge["target"])
                    for edge in node_edges
                }
                mapping.setdefault("default", default_target)

                def make_route(branch_mapping: Dict[str, str]) -> Callable[[WorkflowState], str]:
                    def route(state: WorkflowState) -> str:
                        branch = str(state.get("branch") or "default")
                        return branch if branch in branch_mapping else "default"

                    return route

                graph.add_conditional_edges(node_id, make_route(mapping), mapping)
            else:
                # Demo 编排默认单路串联；多出口时保留第一条并在轨迹中可审计。
                graph.add_edge(node_id, str(node_edges[0]["target"]))
        return graph.compile()

    @staticmethod
    def _entry_node(nodes: List[Dict[str, Any]]) -> str:
        """入口节点：优先 trigger，否则第一个节点。"""
        for node in nodes:
            if node.get("type") == "trigger":
                return str(node["id"])
        return str(nodes[0]["id"])

    # ------------------------------------------------------------------
    # 业务辅助
    # ------------------------------------------------------------------
    def _offline_reasoner(self, state: WorkflowState, prompt: str) -> str:
        """离线确定性诊断生成器：无密钥也能展示完整的 RAG 注入与推理链路。"""
        input_data = state.get("input", {})
        context = state.get("context", {})
        hits = context.get("retrieved", [])
        hit_titles = "、".join(hit.get("title", "未命名") for hit in hits[:3]) or "暂无知识库命中"
        metric = input_data.get("metric", "temperature")
        value = input_data.get("value", "未知")
        device = input_data.get("device_name") or input_data.get("device_id") or "目标设备"
        return (
            f"诊断对象：{device}。当前 {metric}={value}，已命中知识：{hit_titles}。\n"
            "可能原因：① 负载或环境温度升高；② 润滑/传动部件磨损导致振动传导；③ 传感器漂移或通讯延迟。\n"
            "建议处置：1. 立即复核最近 30 分钟趋势并与基线对比；2. 按 SOP 降载运行并检查冷却/润滑；"
            "3. 若指标继续越限，创建高优先级工单并下发巡检指令；4. 完成后回写数据总线闭环。\n"
            "本次回答由离线 Mock 推理生成，配置真实 LLM 密钥后同一提示词可直接切换真实模型。"
        )

    @staticmethod
    def _resolve_value(field: str, state: WorkflowState) -> Any:
        """解析条件字段。"""
        if field.startswith("input."):
            return _deep_get(state.get("input", {}), field[6:])
        if field.startswith("context."):
            return _deep_get(state.get("context", {}), field[8:])
        return _deep_get(state.get("input", {}), field, _deep_get(state.get("context", {}), field))

    @staticmethod
    def _compare(actual: Any, operator_name: str, expected: Any) -> bool:
        """通用条件比较。"""
        try:
            if operator_name in {"gt", ">"}:
                return float(actual) > float(expected)
            if operator_name in {"gte", ">="}:
                return float(actual) >= float(expected)
            if operator_name in {"lt", "<"}:
                return float(actual) < float(expected)
            if operator_name in {"lte", "<="}:
                return float(actual) <= float(expected)
            if operator_name in {"ne", "!="}:
                return actual != expected
            if operator_name == "contains":
                return str(expected) in str(actual)
            return actual == expected
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _risk_score(actual: Any, expected: Any) -> float:
        """将阈值偏离程度映射为 0~100 风险分。"""
        try:
            actual_f = float(actual)
            expected_f = max(0.0001, float(expected))
            ratio = actual_f / expected_f
            return round(max(0.0, min(100.0, ratio * 70.0)), 1)
        except (TypeError, ValueError):
            return 50.0
