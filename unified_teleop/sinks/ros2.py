"""Optional ROS 2 output sinks with lazy imports."""

from __future__ import annotations

import math
from typing import Any, Mapping

from .base import Sink, SinkError


def resolve_ros2_qos(qos: Any) -> Any:
    if qos == "best_effort_latest":
        from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

        return QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
        )
    if qos == "reliable_history_21":
        from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

        return QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=21,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.VOLATILE,
        )
    return qos


class _Ros2Sink(Sink[Mapping[str, Any]]):
    message_module = ""
    message_name = ""
    node_name = "unified_teleop_sink"

    def __init__(self, topic: str, *, node: Any = None, qos: Any = 10) -> None:
        super().__init__()
        self.topic, self.node, self.qos = topic, node, qos
        self._external_node = node
        self._rclpy = self._publisher = self._message_type = None
        self._owns_context = self._owns_node = False

    def _load_ros(self) -> tuple[Any, Any]:
        try:
            import importlib
            import rclpy
            message_type = getattr(importlib.import_module(self.message_module), self.message_name)
            return rclpy, message_type
        except (ImportError, AttributeError) as exc:
            raise SinkError(f"{type(self).__name__} requires ROS 2 and {self.message_module}") from exc

    def _open(self) -> None:
        self._rclpy, self._message_type = self._load_ros()
        try:
            if self.node is None:
                if not self._rclpy.ok():
                    self._rclpy.init(); self._owns_context = True
                self.node = self._rclpy.create_node(self.node_name); self._owns_node = True
            qos = resolve_ros2_qos(self.qos)
            self._publisher = self.node.create_publisher(self._message_type, self.topic, qos)
        except BaseException:
            self._cleanup_ros()
            raise

    def _close(self) -> None:
        self._cleanup_ros()

    def _cleanup_ros(self) -> None:
        if self._publisher is not None and self.node is not None and hasattr(self.node, "destroy_publisher"):
            self.node.destroy_publisher(self._publisher)
        if self._owns_node and self.node is not None and hasattr(self.node, "destroy_node"):
            self.node.destroy_node()
        if self._owns_context and self._rclpy is not None and self._rclpy.ok():
            self._rclpy.shutdown()
        self._publisher = None
        self.node = self._external_node
        self._owns_node = self._owns_context = False


def _finite_values(values: Any, field: str) -> list[float]:
    result = [float(value) for value in values]
    if not all(math.isfinite(value) for value in result):
        raise ValueError(f"{field} contains a non-finite value")
    return result


class Ros2JointStateSink(_Ros2Sink):
    message_module = "sensor_msgs.msg"
    message_name = "JointState"

    def __init__(self, topic: str, *, joint_names: list[str] | tuple[str, ...] | None = None, node: Any = None, qos: Any = 10) -> None:
        super().__init__(topic, node=node, qos=qos)
        self.joint_names = tuple(joint_names or ())

    def _publish(self, payload: Mapping[str, Any]) -> None:
        names = payload.get("name", payload.get("joint_names", self.joint_names))
        positions = payload.get("position", payload.get("joint_position"))
        if names is None or positions is None:
            raise ValueError("JointState payload requires name/joint_names and position/joint_position")
        if len(names) != len(positions):
            raise ValueError("JointState names and positions must have equal length")
        message = self._message_type()
        message.name, message.position = list(names), _finite_values(positions, "position")
        for field in ("velocity", "effort"):
            if payload.get(field) is not None:
                values = _finite_values(payload[field], field)
                if len(values) != len(positions):
                    raise ValueError(f"JointState {field} and positions must have equal length")
                setattr(message, field, values)
        self._publisher.publish(message)


class Ros2FloatArraySink(_Ros2Sink):
    message_module = "std_msgs.msg"
    message_name = "Float32MultiArray"
    node_name = "unified_teleop_tracking_sink"

    def _publish(self, payload: Mapping[str, Any]) -> None:
        keys = ("root_position", "root_orientation", "joint_position")
        if any(payload.get(key) is None for key in keys):
            raise ValueError("RP1 tracking payload requires root_position, root_orientation, and joint_position")
        lengths = tuple(len(payload[key]) for key in keys)
        if lengths[0] != 3 or lengths[1] != 4 or lengths[2] not in {24, 28}:
            raise ValueError("RP1 tracking payload must contain 3 + 4 + 24 or 3 + 4 + 28 values")
        message = self._message_type()
        message.data = _finite_values([value for key in keys for value in payload[key]], "RP1 tracking reference")
        self._publisher.publish(message)
