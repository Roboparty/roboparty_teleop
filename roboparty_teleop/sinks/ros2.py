"""Optional ROS 2 output sinks with lazy imports."""

from __future__ import annotations

from collections.abc import Callable
import logging
import math
import threading
import time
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
    if qos == "reliable_latest":
        from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

        return QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.VOLATILE,
        )
    return qos


class _Ros2Sink(Sink[Mapping[str, Any]]):
    message_module = ""
    message_name = ""
    node_name = "roboparty_teleop_sink"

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


class Ros2FloatArraySink(_Ros2Sink):
    message_module = "std_msgs.msg"
    message_name = "Float32MultiArray"
    node_name = "roboparty_teleop_tracking_sink"

    def __init__(
        self,
        topic: str,
        *,
        node: Any = None,
        qos: Any = 10,
        sparse5_topic: str | None = None,
        sparse5_builder: Callable[[Any], Any] | None = None,
        sparse5_viewer: Any = None,
    ) -> None:
        super().__init__(topic, node=node, qos=qos)
        if (sparse5_topic is None) != (sparse5_builder is None):
            raise ValueError("sparse5_topic and sparse5_builder must be configured together")
        self._sparse5_topic = sparse5_topic
        self._sparse5_builder = sparse5_builder
        self._sparse5_publisher = None
        self._sparse5_viewer = sparse5_viewer

    def _open(self) -> None:
        super()._open()
        if self._sparse5_topic is not None:
            try:
                sparse_topic = self.node.resolve_topic_name(self._sparse5_topic)
                if sparse_topic == self.node.resolve_topic_name(self.topic):
                    raise ValueError("RP1 tracking and sparse5 reference topics must be different")
                self._sparse5_publisher = self.node.create_publisher(
                    self._message_type, sparse_topic, resolve_ros2_qos(self.qos)
                )
            except BaseException:
                self._cleanup_ros()
                raise
            if self._sparse5_viewer is not None:
                try:
                    self._sparse5_viewer.start()
                except Exception as exc:
                    self.node.get_logger().warning(f"Sparse5 viewer could not start: {exc}")
                    self._sparse5_viewer = None

    def _close(self) -> None:
        try:
            if self._sparse5_viewer is not None:
                self._sparse5_viewer.close()
        finally:
            super()._close()

    def _cleanup_ros(self) -> None:
        try:
            if self._sparse5_publisher is not None:
                self.node.destroy_publisher(self._sparse5_publisher)
        finally:
            self._sparse5_publisher = None
            super()._cleanup_ros()

    def _publish(self, payload: Mapping[str, Any]) -> None:
        keys = ("root_position", "root_orientation", "joint_position")
        if any(payload.get(key) is None for key in keys):
            raise ValueError("RP1 tracking payload requires root_position, root_orientation, and joint_position")
        lengths = tuple(len(payload[key]) for key in keys)
        if lengths[0] != 3 or lengths[1] != 4 or lengths[2] not in {24, 28}:
            raise ValueError("RP1 tracking payload must contain 3 + 4 + 24 or 3 + 4 + 28 values")
        message = self._message_type()
        message.data = _finite_values([value for key in keys for value in payload[key]], "RP1 tracking reference")
        sparse_message = None
        if self._sparse5_builder is not None:
            poses = self._sparse5_builder(message.data)
            sparse_message = self._message_type()
            sparse_message.data = poses.reshape(-1).tolist()
        self._publisher.publish(message)
        if sparse_message is not None:
            self._sparse5_publisher.publish(sparse_message)
            if self._sparse5_viewer is not None:
                self._sparse5_viewer.update_pose(poses)


class Ros2HumanPoseSink(_Ros2Sink):
    """Publish named human joint poses as ``sensor_msgs/MultiDOFJointState``.

    Every transform is a position in metres and an orientation in the frame of
    ``header.frame_id``, not relative to the parent joint. ``header.stamp`` is
    the time this computer received the sample.
    """

    message_module = "sensor_msgs.msg"
    message_name = "MultiDOFJointState"
    node_name = "roboparty_teleop_human_sink"

    def _load_ros(self) -> tuple[Any, Any]:
        rclpy, message_type = super()._load_ros()
        try:
            from geometry_msgs.msg import Transform
        except ImportError as exc:
            raise SinkError("Ros2HumanPoseSink requires geometry_msgs.msg") from exc
        self._transform_type = Transform
        return rclpy, message_type

    def _publish(self, payload: Mapping[str, Any]) -> None:
        human = payload.get("human_pose")
        if human is None:
            raise ValueError("human pose output requires a reference with human_pose")
        names, positions, orientations = (
            human["joint_names"], human["position"], human["orientation"]
        )
        if not len(names) == len(positions) == len(orientations):
            raise ValueError("human pose names, positions, and orientations must match")
        message = self._message_type()
        stamp = message.header.stamp
        stamp.sec, stamp.nanosec = divmod(
            int(human["received_timestamp_ns"]), 1_000_000_000
        )
        message.header.frame_id = str(human["frame_id"])
        message.joint_names = [str(name) for name in names]
        transforms = []
        for position, orientation in zip(positions, orientations):
            transform = self._transform_type()
            x, y, z = _finite_values(position, "human position")
            transform.translation.x, transform.translation.y, transform.translation.z = x, y, z
            w, x, y, z = _finite_values(orientation, "human orientation")
            rotation = transform.rotation
            rotation.w, rotation.x, rotation.y, rotation.z = w, x, y, z
            transforms.append(transform)
        message.transforms = transforms
        self._publisher.publish(message)


DEFAULT_DEXHAND_TOPICS: dict[str, str] = {
    "left": "/dexhand_left/cmd",
    "right": "/dexhand_right/cmd",
}


def _validate_dexhand_counts(values: Any) -> list[int]:
    if isinstance(values, (str, bytes)) or not hasattr(values, "__len__"):
        raise ValueError("dexhand payload must contain 6 integer counts in [0, 10000]")
    raw = list(values)
    if len(raw) != 6:
        raise ValueError(f"dexhand payload must contain 6 integer counts, got {len(raw)}")
    counts: list[int] = []
    for value in raw:
        if isinstance(value, bool):
            raise ValueError("dexhand counts must be integers, not bool")
        numeric = float(value)
        if not math.isfinite(numeric):
            raise ValueError("dexhand count contains a non-finite value")
        rounded = int(round(numeric))
        if numeric != float(rounded):
            raise ValueError(f"dexhand count must be an integer, got {value!r}")
        if not 0 <= rounded <= 10000:
            raise ValueError(f"dexhand count {rounded} outside [0, 10000]")
        counts.append(rounded)
    return counts


class Ros2DexHandSink(_Ros2Sink):
    """Publish six RP-Hand motor counts in [0, 10000] as ``std_msgs/Int32MultiArray``."""

    message_module = "std_msgs.msg"
    message_name = "Int32MultiArray"
    node_name = "roboparty_teleop_dexhand_sink"

    def __init__(
        self,
        topic: str | None = None,
        *,
        side: str | None = None,
        node: Any = None,
        qos: Any = "reliable_latest",
    ) -> None:
        if topic is None:
            if side not in DEFAULT_DEXHAND_TOPICS:
                raise ValueError("Ros2DexHandSink requires topic or side in {'left', 'right'}")
            topic = DEFAULT_DEXHAND_TOPICS[side]
        super().__init__(topic, node=node, qos=qos)
        self.side = side
        if side in DEFAULT_DEXHAND_TOPICS:
            self.node_name = f"roboparty_teleop_dexhand_{side}_sink"

    def _publish(self, payload: Mapping[str, Any]) -> None:
        raw = payload.get("counts")
        if raw is None:
            metadata = payload.get("metadata")
            if isinstance(metadata, Mapping) and metadata.get("counts") is not None:
                raw = metadata["counts"]
        if raw is None:
            raw = payload.get("joint_position")
        if raw is None:
            raw = payload.get("data")
        if raw is None:
            raise ValueError("dexhand payload requires counts, joint_position, or data")
        message = self._message_type()
        message.data = _validate_dexhand_counts(raw)
        self._publisher.publish(message)


class Ros2UFOLatentSink(_Ros2Sink):
    """Send encoder z and independent PICO button samples to the deployment."""

    message_module = "std_msgs.msg"
    message_name = "Float32MultiArray"
    node_name = "roboparty_teleop_ufo"

    def __init__(self, topic, *, control_topic, model, robot_xml, checkpoint_id,
                 node=None, qos="best_effort_latest"):
        super().__init__(topic, node=node, qos=qos)
        if not topic or not control_topic or topic == control_topic:
            raise ValueError("latent and control topics must be nonempty and different")
        self.control_topic = control_topic
        self.model, self.robot_xml, self.checkpoint_id = model, robot_xml, checkpoint_id
        self.encoder = None
        self._last_reference_ns = None
        self._controls = None
        self._control_lock = threading.Lock()
        self._last_control = None

    def _open(self):
        from std_msgs.msg import MultiArrayDimension, UInt64MultiArray
        from ..processors.ufo_encoder import UFOReferenceEncoder

        self.encoder = UFOReferenceEncoder(self.model, self.robot_xml, self.checkpoint_id)
        self._last_reference_ns = None
        self._dimension_type, self._control_type = MultiArrayDimension, UInt64MultiArray
        with self._control_lock:
            self._last_control = None
        if self.node is None:
            import rclpy
            from rclpy.signals import SignalHandlerOptions

            if not rclpy.ok():
                # Keep DDS alive until close() has sent stop, including on Ctrl+C.
                rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
                self._owns_context = True
        super()._open()
        try:
            self._controls = self.node.create_publisher(UInt64MultiArray, self.control_topic, 10)
        except BaseException:
            super()._close()
            raise

    def on_source_sample(self, frame):
        from ..sources.xrobot import _button_error

        stamp = frame.received_monotonic_ns
        if self._source_unix_ns(stamp) is None:
            return
        buttons = {}
        for side in ("right", "left"):
            controller = frame.controllers.get(side)
            for field, key in (("primary", "key_one"), ("secondary", "key_two")):
                value = (controller.get(f"{field}_button", controller.get(field))
                         if isinstance(controller, Mapping) else getattr(controller, field, None))
                if _button_error(value) is not None:
                    return
                buttons[f"{side}_{key}"] = bool(value)
        identity = (frame.component_timestamps.get("controllers", frame.timestamp_ns),
                    tuple(buttons.values()))
        with self._control_lock:
            source_unix_ns = self._source_unix_ns(stamp)
            if self._controls is None or identity == self._last_control or source_unix_ns is None:
                return
            # Send buttons at ingress so encoding cannot delay or discard a stop.
            message = self._control_type()
            message.data = [source_unix_ns, sum(int(value) << i for i, value in enumerate(buttons.values()))]
            message.layout.dim = [self._dimension(f"ufo/{self.checkpoint_id}", 2)]
            self._controls.publish(message)
            self._last_control = identity

    @staticmethod
    def _source_unix_ns(stamp):
        now = time.monotonic_ns()
        if type(stamp) is not int or stamp <= 0 or not 0 <= now - stamp < 200_000_000:
            return None
        return time.time_ns() - (now - stamp)

    def _dimension(self, label, size):
        dim = self._dimension_type()
        dim.label, dim.size, dim.stride = label, size, size
        return dim

    def _publish(self, payload):
        stamp = payload.get("metadata", {}).get("input_observed_monotonic_ns")
        if self._source_unix_ns(stamp) is None:
            self.encoder.reset()
            self._last_reference_ns = None
            return
        if self._last_reference_ns is not None:
            if stamp < self._last_reference_ns:
                return
            if stamp - self._last_reference_ns > 200_000_000:
                # Reseed after a pause or a device clock restart with no encoder progress.
                self.encoder.reset()
        previous_stamp = self.encoder.last_stamp
        z = self.encoder.encode(payload)
        if self.encoder.last_stamp != previous_stamp:
            self._last_reference_ns = stamp
        source_unix_ns = self._source_unix_ns(stamp)
        if z is None or source_unix_ns is None:
            return
        message = self._message_type()
        message.data = z.tolist()
        message.layout.dim = [self._dimension(f"ufo/{self.checkpoint_id}/{source_unix_ns}", 256)]
        self._publisher.publish(message)

    def stop_controls(self):
        """Send Stop and close ingress without touching an in-flight encoder."""
        with self._control_lock:
            try:
                if self._controls is not None:
                    from rclpy.duration import Duration

                    # Serialize shutdown with ingress; Stop must be the final control message.
                    message = self._control_type()
                    message.layout.dim = [self._dimension(f"ufo/{self.checkpoint_id}/stop", 0)]
                    self._controls.publish(message)
                    if not self._controls.wait_for_all_acked(Duration(seconds=0.2)):
                        raise TimeoutError("UFO stop notification was not acknowledged before shutdown")
            except Exception:
                logging.getLogger(__name__).exception("UFO stop notification failed; deploy may only see a stream timeout")
                raise
            finally:
                if self._controls is not None:
                    publisher, self._controls = self._controls, None
                    self.node.destroy_publisher(publisher)

    def _close(self):
        try:
            self.stop_controls()
        finally:
            try:
                if self.encoder is not None:
                    self.encoder.reset()
            finally:
                super()._close()
