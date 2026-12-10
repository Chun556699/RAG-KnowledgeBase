"""
MQTT / 工业数据总线桥接层。

默认运行在内置模拟总线模式：发布、订阅、遥测入库、事件审计全部真实发生在本地，
无需外部 broker，适合面试演示与离线测试。配置 MQTT_ENABLED=true 后，会通过 aiomqtt
连接真实 broker；桥接失败不会阻塞 API，而是在状态中显式暴露。
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Any, Dict, List, Optional

from app.industrial.store import IndustrialStore
from app.utils.logger import get_logger

logger = get_logger(__name__)


class MQTTBridge:
    """MQTT 桥接与本地模拟数据总线。"""

    def __init__(
        self,
        *,
        store: IndustrialStore,
        enabled: bool,
        host: str,
        port: int,
        topic_prefix: str,
        client_id: str,
    ) -> None:
        self.store = store
        self.enabled = enabled
        self.host = host
        self.port = port
        self.topic_prefix = topic_prefix.rstrip("/")
        self.client_id = client_id
        self._connected = False
        self._last_error = ""
        self._task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._client: Any = None

    @property
    def mode(self) -> str:
        """当前模式。"""
        if not self.enabled:
            return "simulated"
        return "real" if self._connected else "simulated"

    async def start(self) -> None:
        """启动真实 MQTT 监听任务；失败只记录状态，不影响应用启动。"""
        if not self.enabled:
            logger.info("MQTT 未启用，使用内置模拟数据总线")
            return
        try:
            import aiomqtt  # noqa: F401  # type: ignore
        except ImportError as exc:  # pragma: no cover - 依赖已在 requirements 中，防御处理
            self._last_error = f"未安装 aiomqtt: {exc}"
            return
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._listen_loop(), name="industrial-mqtt-listener")

    async def stop(self) -> None:
        """停止监听任务。"""
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._connected = False
        self._client = None

    async def _listen_loop(self) -> None:
        """连接 broker、订阅遥测并入库。"""
        try:
            import aiomqtt  # type: ignore

            async with aiomqtt.Client(
                hostname=self.host,
                port=self.port,
                identifier=self.client_id,
            ) as client:
                self._client = client
                self._connected = True
                self._last_error = ""
                topic = f"{self.topic_prefix}/#"
                await client.subscribe(topic)
                logger.info("MQTT 已连接并订阅 %s", topic)
                async for message in client.messages:
                    await self._handle_message(str(message.topic), message.payload)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - broker 不可用不应阻塞主服务
            self._connected = False
            self._client = None
            self._last_error = str(exc)
            logger.warning("MQTT 桥接不可用，继续使用模拟总线: %s", exc)

    async def _handle_message(self, topic: str, payload_bytes: bytes) -> None:
        """处理真实 MQTT 遥测消息。"""
        try:
            payload = json.loads(payload_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {"raw": payload_bytes.decode("utf-8", errors="ignore")}
        self.store.log_event(
            level="info",
            source="mqtt",
            message=f"收到 MQTT 消息 {topic}",
            payload=payload,
        )
        device_id = payload.get("device_id")
        metric = payload.get("metric")
        value = payload.get("value")
        if device_id and metric and value is not None:
            self.store.add_telemetry(
                str(device_id),
                {
                    "metric": str(metric),
                    "value": float(value),
                    "unit": str(payload.get("unit", "")),
                    "topic": topic,
                },
            )

    def publish(self, topic: str, payload: Dict[str, Any], retain: bool = False) -> Dict[str, Any]:
        """
        发布消息。

        无论是否连接真实 broker，都会先写入本地数据总线事件，保证 Demo 链路闭环；
        真实连接可用时，尽力投递到 MQTT broker。
        """
        event = self.store.log_event(
            level="info",
            source="mqtt-publish",
            message=f"发布消息到 {topic}",
            payload={"topic": topic, "payload": payload, "retain": retain},
        )
        delivered = False
        delivery_mode = "simulated"
        if self.enabled and self._connected and self._client and self._loop:
            try:
                message = json.dumps(payload, ensure_ascii=False)
                try:
                    running_loop = asyncio.get_running_loop()
                    in_loop_thread = running_loop is self._loop
                except RuntimeError:
                    in_loop_thread = False

                if in_loop_thread:
                    # publish() 由 FastAPI 协程上下文同步调用；这里不能 future.result() 阻塞事件循环。
                    self._loop.create_task(self._client.publish(topic, message, retain=retain))
                else:
                    future = asyncio.run_coroutine_threadsafe(
                        self._client.publish(topic, message, retain=retain),
                        self._loop,
                    )
                    future.result(timeout=2)
                delivered = True
                delivery_mode = "real"
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                logger.warning("MQTT 发布失败，已保留模拟总线事件: %s", exc)
        return {
            "event_id": event["id"],
            "topic": topic,
            "delivered": delivered,
            "mode": delivery_mode,
        }

    def ingest_http_report(self, source: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """将标准 REST 报数统一写入数据总线，并按设备遥测格式入库。"""
        event = self.store.log_event(
            level="info",
            source=source,
            message="REST 数据上报进入工业数据总线",
            payload=payload,
        )
        ingested = 0
        device_id = payload.get("device_id")
        metrics = payload.get("metrics")
        if device_id and isinstance(metrics, dict):
            for metric, value in metrics.items():
                try:
                    self.store.add_telemetry(
                        str(device_id),
                        {
                            "metric": str(metric),
                            "value": float(value),
                            "unit": str(payload.get("units", {}).get(metric, "")),
                            "topic": f"rest/{source}/{device_id}",
                        },
                    )
                    ingested += 1
                except (TypeError, ValueError):
                    continue
        return {"event_id": event["id"], "ingested_metrics": ingested}

    def simulate_tick(self) -> Dict[str, Any]:
        """
        生成一轮高保真模拟遥测。

        指标围绕设备类型基线波动；少量越限样本可触发大屏告警与 Agent 演示。
        """
        devices = self.store.list_devices()
        now = time.time()
        generated: List[Dict[str, Any]] = []
        rng = random.Random()
        baselines = {
            "cnc": {"temperature": (58, 9, "°C"), "vibration": (2.8, 1.2, "mm/s"), "power": (18, 4, "kW")},
            "robot": {"temperature": (46, 6, "°C"), "vibration": (1.8, 0.7, "mm/s"), "power": (9, 2, "kW")},
            "compressor": {"pressure": (0.72, 0.1, "MPa"), "temperature": (66, 8, "°C"), "power": (24, 5, "kW")},
            "conveyor": {"temperature": (42, 5, "°C"), "vibration": (2.0, 0.8, "mm/s"), "power": (7, 1.5, "kW")},
            "energy": {"power": (86, 16, "kW"), "power_factor": (0.92, 0.03, "")},
        }
        worst_status = "online"
        for device in devices:
            profile = baselines.get(device["type"], baselines["cnc"])
            metric, (base, spread, unit) = rng.choice(list(profile.items()))
            value = max(0.0, rng.gauss(base, spread))
            # 约 15% 概率制造越限样本，便于演示告警链路
            if rng.random() < 0.15:
                value += spread * rng.uniform(1.5, 2.8)
            value = round(value, 2)
            topic = device.get("mqtt_topic") or f"{self.topic_prefix}/{device['id']}/telemetry"
            point = self.store.add_telemetry(
                device["id"],
                {
                    "metric": metric,
                    "value": value,
                    "unit": unit,
                    "topic": topic,
                    "created_at": now,
                },
            )
            generated.append(point)
            if (metric == "temperature" and value > 78) or (metric == "vibration" and value > 4.8):
                self.store.update_device(device["id"], {"status": "critical", "health": max(35, device["health"] - 8)})
                worst_status = "critical"
            elif (metric == "temperature" and value > 68) or (metric == "vibration" and value > 3.8):
                self.store.update_device(device["id"], {"status": "warning", "health": max(55, device["health"] - 3)})
                worst_status = "warning" if worst_status != "critical" else worst_status
        self.store.log_event(
            level="warning" if worst_status != "online" else "info",
            source="simulator",
            message=f"模拟数据总线产生 {len(generated)} 条遥测",
            payload={"count": len(generated), "worst_status": worst_status},
        )
        return {"generated": len(generated), "points": generated, "worst_status": worst_status}

    def status(self) -> Dict[str, Any]:
        """返回桥接状态。"""
        return {
            "enabled": self.enabled,
            "connected": self._connected,
            "mode": self.mode,
            "host": self.host,
            "port": self.port,
            "topic_prefix": self.topic_prefix,
            "last_error": self._last_error,
        }
