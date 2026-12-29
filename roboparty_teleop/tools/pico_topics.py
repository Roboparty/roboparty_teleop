"""Publish raw Pico body / hand / controller tracking on ROS 2 topics.

Hand tracking is not retargeted. A viser viewer can subscribe to the hand
topics and draw the 26-joint skeletons directly.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field, replace
from html import escape
from pathlib import Path
import signal
import sys
import threading
import time
from types import MappingProxyType
from typing import Any, Iterable, Mapping

import numpy as np

from ..acquisition import AcquisitionPlan
from ..contract import (
    BODY_JOINT_NAMES,
    HAND_JOINT_NAMES,
    ControllerState,
    HandState,
    PoseState,
    TeleopFrame,
)
from ..normalizer import XRobotFrameNormalizer
from ..processors.pico_motion import PICO_PARENT_INDICES
from ..runtime.component_delta import SourceComponentTracker
from ..runtime.interrupt import restore_default_signals, run_with_timeout
from ..selector import FrameSelector
from ..sources.xrobot import XRobotPollingSource
from ..pico_topics_names import TOPICS, resolve_topic_names
from ..visualization.pico_hand_style import (
    HAND_PARENT_INDICES,
    PICO_BODY_COLOR,
    PICO_CONTROLLER_COLORS,
    PICO_HAND_SIDE_COLORS,
)

FRAME_ID = "xrobot_right_handed"
DEFAULT_VIEW_PORT = 8081
_SIDES = ("left", "right")

@dataclass(frozen=True, slots=True)
class HandPayload:
    active: bool
    timestamp_ns: int
    positions: np.ndarray | None = None
    quaternions_xyzw: np.ndarray | None = None


@dataclass(frozen=True, slots=True)
class ControllerPayload:
    timestamp_ns: int
    trigger: float | None = None
    grip: float | None = None
    axis: tuple[float, float] | None = None
    primary: bool | None = None
    secondary: bool | None = None
    axis_click: bool | None = None
    position: tuple[float, float, float] | None = None
    quaternion_xyzw: tuple[float, float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class PicoStreamPayload:
    timestamp_ns: int
    body_timestamp_ns: int | None = None
    body_positions: np.ndarray | None = None
    body_quaternions_xyzw: np.ndarray | None = None
    hands: Mapping[str, HandPayload | None] = field(default_factory=dict)
    controllers: Mapping[str, ControllerPayload | None] = field(default_factory=dict)


def ns_to_stamp(timestamp_ns: int) -> tuple[int, int]:
    stamp = max(0, int(timestamp_ns))
    return stamp // 1_000_000_000, stamp % 1_000_000_000


def pose_to_xyzw(pose: PoseState) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
    w, x, y, z = pose.quaternion_wxyz
    return pose.position, (x, y, z, w)


def poses_to_arrays(poses: tuple[PoseState, ...]) -> tuple[np.ndarray, np.ndarray]:
    positions = np.empty((len(poses), 3), dtype=np.float64)
    quaternions = np.empty((len(poses), 4), dtype=np.float64)
    for index, pose in enumerate(poses):
        position, quaternion = pose_to_xyzw(pose)
        positions[index] = position
        quaternions[index] = quaternion
    return positions, quaternions


def bone_segments(positions: np.ndarray, parents: tuple[int, ...]) -> np.ndarray:
    if positions.shape != (len(parents), 3):
        raise ValueError(f"positions must have shape ({len(parents)}, 3), got {positions.shape}")
    segments = [
        (positions[parent], positions[child])
        for child, parent in enumerate(parents)
        if parent >= 0
    ]
    if not segments:
        return np.zeros((0, 2, 3), dtype=np.float32)
    return np.asarray(segments, dtype=np.float32)


def hand_bone_segments(positions: np.ndarray) -> np.ndarray:
    return bone_segments(positions, HAND_PARENT_INDICES)


def body_bone_segments(positions: np.ndarray) -> np.ndarray:
    return bone_segments(positions, PICO_PARENT_INDICES)


def _hand_payload(hand: HandState | None) -> HandPayload | None:
    if hand is None or hand.active is None:
        return None
    positions = quaternions = None
    if (
        hand.active
        and hand.joints is not None
        and len(hand.joints) == len(HAND_JOINT_NAMES)
    ):
        positions, quaternions = poses_to_arrays(hand.joints)
    return HandPayload(
        active=bool(hand.active),
        timestamp_ns=int(hand.timestamp_ns),
        positions=positions,
        quaternions_xyzw=quaternions,
    )


def _controller_payload(controller: ControllerState | None, timestamp_ns: int) -> ControllerPayload | None:
    if controller is None:
        return None
    position = quaternion = None
    if controller.pose is not None:
        position, quaternion = pose_to_xyzw(controller.pose)
    return ControllerPayload(
        timestamp_ns=int(getattr(controller.pose, "timestamp_ns", timestamp_ns) or timestamp_ns),
        trigger=None if controller.trigger is None else float(controller.trigger),
        grip=None if controller.grip is None else float(controller.grip),
        axis=(
            None
            if controller.axis is None
            else (float(controller.axis[0]), float(controller.axis[1]))
        ),
        primary=None if controller.primary is None else bool(controller.primary),
        secondary=None if controller.secondary is None else bool(controller.secondary),
        axis_click=None if controller.axis_click is None else bool(controller.axis_click),
        position=position,
        quaternion_xyzw=quaternion,
    )


def payload_from_frame(frame: TeleopFrame) -> PicoStreamPayload:
    body_positions = body_quaternions = None
    if frame.body is not None:
        body_positions, body_quaternions = poses_to_arrays(tuple(frame.body.poses))
    return PicoStreamPayload(
        timestamp_ns=int(frame.timestamp_ns),
        body_timestamp_ns=(
            None if frame.body is None else int(frame.body.timestamp_ns)
        ),
        body_positions=body_positions,
        body_quaternions_xyzw=body_quaternions,
        hands={
            side: payload
            for side, hand in frame.hands.items()
            if (payload := _hand_payload(hand)) is not None
        },
        controllers={
            "left": _controller_payload(frame.controllers.get("left"), frame.timestamp_ns),
            "right": _controller_payload(frame.controllers.get("right"), frame.timestamp_ns),
        },
    )


def _tracking_qos():
    from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

    return QoSProfile(
        history=HistoryPolicy.KEEP_LAST,
        depth=1,
        reliability=ReliabilityPolicy.BEST_EFFORT,
        durability=DurabilityPolicy.VOLATILE,
    )


def _fill_pose(message: Any, position: Any, quaternion_xyzw: Any) -> None:
    message.position.x, message.position.y, message.position.z = (float(value) for value in position)
    (
        message.orientation.x,
        message.orientation.y,
        message.orientation.z,
        message.orientation.w,
    ) = (float(value) for value in quaternion_xyzw)


def _stamp_header(header: Any, timestamp_ns: int) -> None:
    sec, nanosec = ns_to_stamp(timestamp_ns)
    header.stamp.sec = sec
    header.stamp.nanosec = nanosec
    header.frame_id = FRAME_ID


def _pose_array(message_type: Any, timestamp_ns: int, positions: np.ndarray | None, quaternions: np.ndarray | None) -> Any:
    from geometry_msgs.msg import Pose

    message = message_type()
    _stamp_header(message.header, timestamp_ns)
    if positions is None or quaternions is None:
        return message
    for position, quaternion in zip(positions, quaternions):
        pose = Pose()
        _fill_pose(pose, position, quaternion)
        message.poses.append(pose)
    return message


def _pose_arrays_from_msg(message: Any) -> tuple[np.ndarray, np.ndarray]:
    count = len(message.poses)
    positions = np.empty((count, 3), dtype=np.float64)
    quaternions = np.empty((count, 4), dtype=np.float64)
    for index, pose in enumerate(message.poses):
        positions[index] = (pose.position.x, pose.position.y, pose.position.z)
        quaternions[index] = (
            pose.orientation.x,
            pose.orientation.y,
            pose.orientation.z,
            pose.orientation.w,
        )
    return positions, quaternions


class PicoTopicBridge:
    """One ROS 2 node that can publish Pico streams and subscribe for the viewer."""

    def __init__(
        self,
        *,
        publish: bool,
        subscribe: bool,
        node_name: str = "pico_topics",
        topics: Mapping[str, str] | None = None,
    ) -> None:
        if not publish and not subscribe:
            raise ValueError("PicoTopicBridge requires publish and/or subscribe")
        self.publish = bool(publish)
        self.subscribe = bool(subscribe)
        self.node_name = node_name
        self.topics = resolve_topic_names(topics)
        self._rclpy = None
        self._node = None
        self._owns_context = False
        self._publishers: dict[str, Any] = {}
        self._subscriptions: list[Any] = []
        self._lock = threading.Lock()
        self.latest: PicoStreamPayload | None = None
        self._PoseArray = self._PoseStamped = self._Bool = self._Joy = None

    def open(self) -> None:
        try:
            import rclpy
            from geometry_msgs.msg import PoseArray, PoseStamped
            from sensor_msgs.msg import Joy
            from std_msgs.msg import Bool
        except ImportError as exc:
            raise RuntimeError(
                "pico topics require ROS 2 Python packages: rclpy, geometry_msgs, sensor_msgs, std_msgs"
            ) from exc
        self._rclpy = rclpy
        self._PoseArray, self._PoseStamped, self._Bool, self._Joy = PoseArray, PoseStamped, Bool, Joy
        if not rclpy.ok():
            from rclpy.signals import SignalHandlerOptions

            # The observer can be first to initialize the shared ROS context.
            # Do not tear it down on SIGINT while deploy services are spinning.
            rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
            self._owns_context = True
        self._node = rclpy.create_node(self.node_name)
        qos = _tracking_qos()
        if self.publish:
            for key, topic in self.topics.items():
                if key.endswith("_active"):
                    message_type = Bool
                elif key.endswith("_joy"):
                    message_type = Joy
                elif key.endswith("_poses"):
                    message_type = PoseArray
                else:
                    message_type = PoseStamped
                self._publishers[key] = self._node.create_publisher(message_type, topic, qos)
        if self.subscribe:
            self._subscriptions.append(
                self._node.create_subscription(
                    PoseArray, self.topics["hand_left_poses"], lambda msg: self._on_hand("left", msg), qos
                )
            )
            self._subscriptions.append(
                self._node.create_subscription(
                    PoseArray, self.topics["hand_right_poses"], lambda msg: self._on_hand("right", msg), qos
                )
            )
            self._subscriptions.append(
                self._node.create_subscription(
                    Bool, self.topics["hand_left_active"], lambda msg: self._on_hand_active("left", msg), qos
                )
            )
            self._subscriptions.append(
                self._node.create_subscription(
                    Bool, self.topics["hand_right_active"], lambda msg: self._on_hand_active("right", msg), qos
                )
            )
            self._subscriptions.append(
                self._node.create_subscription(PoseArray, self.topics["body_poses"], self._on_body, qos)
            )
            self._subscriptions.append(
                self._node.create_subscription(
                    PoseStamped,
                    self.topics["controller_left_pose"],
                    lambda msg: self._on_controller_pose("left", msg),
                    qos,
                )
            )
            self._subscriptions.append(
                self._node.create_subscription(
                    PoseStamped,
                    self.topics["controller_right_pose"],
                    lambda msg: self._on_controller_pose("right", msg),
                    qos,
                )
            )

    def spin_once(self, timeout_s: float = 0.0) -> None:
        if self._rclpy is None or self._node is None:
            return
        self._rclpy.spin_once(self._node, timeout_sec=max(0.0, timeout_s))

    def _publish_body(self, payload: PicoStreamPayload) -> None:
        stamp = (
            payload.timestamp_ns
            if payload.body_timestamp_ns is None
            else payload.body_timestamp_ns
        )
        self._publishers["body_poses"].publish(
            _pose_array(
                self._PoseArray,
                int(stamp),
                payload.body_positions,
                payload.body_quaternions_xyzw,
            )
        )

    def _publish_hand(self, payload: PicoStreamPayload, side: str) -> None:
        stamp = int(payload.timestamp_ns)
        hand = payload.hands.get(side)
        if hand is None:
            return
        active = self._Bool()
        active.data = bool(hand.active)
        self._publishers[f"hand_{side}_active"].publish(active)
        hand_stamp = int(hand.timestamp_ns)
        self._publishers[f"hand_{side}_poses"].publish(
            _pose_array(
                self._PoseArray,
                hand_stamp,
                hand.positions,
                hand.quaternions_xyzw,
            )
        )

    def _publish_controller_joy(
        self, payload: PicoStreamPayload, side: str
    ) -> None:
        controller = payload.controllers.get(side)
        if (
            controller is None
            or controller.trigger is None
            or controller.grip is None
            or controller.axis is None
            or controller.primary is None
            or controller.secondary is None
            or controller.axis_click is None
        ):
            return
        joy = self._Joy()
        _stamp_header(joy.header, controller.timestamp_ns)
        joy.axes = [
            controller.trigger,
            controller.grip,
            controller.axis[0],
            controller.axis[1],
        ]
        joy.buttons = [
            int(controller.primary),
            int(controller.secondary),
            int(controller.axis_click),
        ]
        self._publishers[f"controller_{side}_joy"].publish(joy)

    def _publish_controller_pose(
        self, payload: PicoStreamPayload, side: str
    ) -> None:
        controller = payload.controllers.get(side)
        if (
            controller is None
            or controller.position is None
            or controller.quaternion_xyzw is None
        ):
            return
        pose = self._PoseStamped()
        _stamp_header(pose.header, controller.timestamp_ns)
        _fill_pose(pose.pose, controller.position, controller.quaternion_xyzw)
        self._publishers[f"controller_{side}_pose"].publish(pose)

    def publish_payload(
        self,
        payload: PicoStreamPayload,
        *,
        components: frozenset[str] | set[str] | None = None,
    ) -> None:
        if not self.publish:
            return
        selected = None if components is None else frozenset(components)
        if selected is None or "body" in selected:
            self._publish_body(payload)

        hand_tokens = set() if selected is None else {
            token for token in selected if token.startswith("hand:")
        }
        hand_sides = (
            set(_SIDES)
            if selected is None or ("hands" in selected and not hand_tokens)
            else {token.split(":", 1)[1] for token in hand_tokens}
        )
        for side in _SIDES:
            if side in hand_sides:
                self._publish_hand(payload, side)

        controller_tokens = set() if selected is None else {
            token for token in selected if token.startswith("controller:")
        }
        if selected is None or ("controllers" in selected and not controller_tokens):
            controller_tokens = {
                f"controller:{side}:{kind}"
                for side in _SIDES
                for kind in ("joy", "pose")
            }
        for side in _SIDES:
            if f"controller:{side}:joy" in controller_tokens:
                self._publish_controller_joy(payload, side)
            if f"controller:{side}:pose" in controller_tokens:
                self._publish_controller_pose(payload, side)

    def _replace_latest(self, **updates: Any) -> None:
        with self._lock:
            current = self.latest or PicoStreamPayload(timestamp_ns=0)
            hands = dict(current.hands)
            controllers = dict(current.controllers)
            if "hands" in updates:
                hands.update(updates.pop("hands") or {})
            if "controllers" in updates:
                controllers.update(updates.pop("controllers") or {})
            values = {
                "timestamp_ns": current.timestamp_ns,
                "body_timestamp_ns": current.body_timestamp_ns,
                "body_positions": current.body_positions,
                "body_quaternions_xyzw": current.body_quaternions_xyzw,
            }
            values.update(updates)
            self.latest = PicoStreamPayload(
                timestamp_ns=int(values["timestamp_ns"]),
                body_timestamp_ns=values["body_timestamp_ns"],
                body_positions=values["body_positions"],
                body_quaternions_xyzw=values["body_quaternions_xyzw"],
                hands=hands,
                controllers=controllers,
            )

    def _on_hand(self, side: str, message: Any) -> None:
        timestamp_ns = int(message.header.stamp.sec) * 1_000_000_000 + int(message.header.stamp.nanosec)
        if not message.poses:
            current = self.snapshot()
            previous = None if current is None else current.hands.get(side)
            self._replace_latest(
                timestamp_ns=timestamp_ns,
                hands={
                    side: (
                        None
                        if previous is None
                        else HandPayload(
                            active=previous.active,
                            timestamp_ns=timestamp_ns,
                        )
                    )
                },
            )
            return
        positions, quaternions = _pose_arrays_from_msg(message)
        if positions.shape[0] != len(HAND_JOINT_NAMES):
            return
        current = self.snapshot()
        previous = None if current is None else current.hands.get(side)
        active = True if previous is None else previous.active
        self._replace_latest(
            timestamp_ns=timestamp_ns,
            hands={
                side: HandPayload(
                    active=active,
                    timestamp_ns=timestamp_ns,
                    positions=positions,
                    quaternions_xyzw=quaternions,
                )
            },
        )

    def _on_hand_active(self, side: str, message: Any) -> None:
        current = self.snapshot()
        previous = None if current is None else current.hands.get(side)
        timestamp_ns = 0 if current is None else int(current.timestamp_ns)
        active = bool(message.data)
        self._replace_latest(
            hands={
                side: HandPayload(
                    active=active,
                    timestamp_ns=(
                        timestamp_ns
                        if previous is None
                        else int(previous.timestamp_ns)
                    ),
                    positions=(
                        previous.positions
                        if active and previous is not None
                        else None
                    ),
                    quaternions_xyzw=(
                        previous.quaternions_xyzw
                        if active and previous is not None
                        else None
                    ),
                )
            }
        )

    def _on_body(self, message: Any) -> None:
        timestamp_ns = int(message.header.stamp.sec) * 1_000_000_000 + int(message.header.stamp.nanosec)
        if not message.poses:
            self._replace_latest(
                timestamp_ns=timestamp_ns,
                body_timestamp_ns=timestamp_ns,
                body_positions=None,
                body_quaternions_xyzw=None,
            )
            return
        positions, quaternions = _pose_arrays_from_msg(message)
        if positions.shape[0] != len(BODY_JOINT_NAMES):
            return
        self._replace_latest(
            timestamp_ns=timestamp_ns,
            body_timestamp_ns=timestamp_ns,
            body_positions=positions,
            body_quaternions_xyzw=quaternions,
        )

    def _on_controller_pose(self, side: str, message: Any) -> None:
        timestamp_ns = int(message.header.stamp.sec) * 1_000_000_000 + int(message.header.stamp.nanosec)
        pose = message.pose
        self._replace_latest(
            timestamp_ns=timestamp_ns,
            controllers={
                side: ControllerPayload(
                    timestamp_ns=timestamp_ns,
                    position=(pose.position.x, pose.position.y, pose.position.z),
                    quaternion_xyzw=(
                        pose.orientation.x,
                        pose.orientation.y,
                        pose.orientation.z,
                        pose.orientation.w,
                    ),
                )
            },
        )

    def snapshot(self) -> PicoStreamPayload | None:
        with self._lock:
            return self.latest

    def close(self) -> None:
        if self._node is not None:
            self._node.destroy_node()
        if self._owns_context and self._rclpy is not None and self._rclpy.ok():
            self._rclpy.shutdown()
        self._node = None
        self._publishers.clear()
        self._subscriptions.clear()


class PicoTopicObserver:
    """Publish selected TeleopFrames to /pico/* without owning GMR or viser."""

    def __init__(
        self,
        *,
        required: bool = False,
        node_name: str = "pico_topic_sidecar",
        topics: Mapping[str, str] | None = None,
        components: Iterable[str] | None = None,
    ) -> None:
        self.required = bool(required)
        self.node_name = node_name
        self.topics = resolve_topic_names(topics)
        self.components = (
            None if components is None else frozenset(components)
        )
        self._bridge: PicoTopicBridge | None = None
        self._error: BaseException | None = None

    def start(self) -> None:
        try:
            bridge = PicoTopicBridge(
                publish=True,
                subscribe=False,
                node_name=self.node_name,
                topics=self.topics,
            )
            bridge.open()
        except BaseException as exc:
            self._error = exc
            print(
                f"pico topics disabled after start failure: {exc}",
                file=sys.stderr,
            )
            if self.required:
                raise
            return
        self._bridge = bridge

    def on_selected_frame(self, frame: Any) -> None:
        if self._bridge is None:
            return
        try:
            selected = (
                None
                if self.components is None
                else self.components & {"body", "hands", "controllers"}
            )
            payload = payload_from_frame(frame)
            if selected is None:
                self._bridge.publish_payload(payload)
            else:
                self._bridge.publish_payload(payload, components=selected)
        except BaseException as exc:
            self._error = exc
            if self.required:
                raise RuntimeError("required pico topic publisher failed") from exc
            print(f"pico topics publish failed: {exc}", file=sys.stderr)

    def on_component_frame(
        self, frame: Any, changed_components: frozenset[str]
    ) -> None:
        if self._bridge is None:
            return
        try:
            self._bridge.publish_payload(
                payload_from_frame(frame), components=changed_components
            )
        except BaseException as exc:
            self._error = exc
            if self.required:
                raise RuntimeError("required pico topic publisher failed") from exc
            print(f"pico topics publish failed: {exc}", file=sys.stderr)

    def submit(self, snapshot: Any) -> None:
        """Viser observer protocol; topic publication uses the frame hooks."""

    def raise_if_failed(self) -> None:
        if self.required and self._error is not None:
            raise RuntimeError("required pico topic publisher failed") from self._error

    def close(self) -> None:
        bridge = self._bridge
        self._bridge = None
        if bridge is not None:
            try:
                bridge.close()
            except Exception:
                pass


class PicoHandViewer:
    """Draw subscribed Pico hand skeletons in viser. No retarget."""

    def __init__(
        self,
        *,
        port: int = DEFAULT_VIEW_PORT,
        show_body: bool = False,
        show_controllers: bool = False,
    ) -> None:
        import viser

        self.show_body = bool(show_body)
        self.show_controllers = bool(show_controllers)
        self.server = viser.ViserServer(label="pico-hand-topics", port=int(port))
        self.server.scene.add_grid(
            "/world/grid",
            plane="xy",
            position=(0.0, 0.0, 0.0),
            width=4.0,
            height=4.0,
            cell_size=0.1,
            section_size=1.0,
        )
        self.server.scene.add_frame(
            "/world/origin",
            show_axes=True,
            axes_length=0.15,
            axes_radius=0.006,
            origin_radius=0.01,
        )
        self._status = self.server.gui.add_markdown("**Pico hands:** waiting for `/pico/hand/*/poses`")
        self._points: dict[str, Any] = {}
        self._lines: dict[str, Any] = {}
        self._frames: dict[str, Any] = {}

    def render(self, payload: PicoStreamPayload | None) -> None:
        if payload is None:
            self._status.content = "**Pico hands:** waiting for `/pico/hand/*/poses`"
            return
        self._render_skeleton("hand_left", payload.hands.get("left"), PICO_HAND_SIDE_COLORS["left"])
        self._render_skeleton("hand_right", payload.hands.get("right"), PICO_HAND_SIDE_COLORS["right"])
        if self.show_body:
            if payload.body_positions is not None:
                self._render_points("body", payload.body_positions, PICO_BODY_COLOR, point_size=0.016)
                self._render_lines("body", body_bone_segments(payload.body_positions), PICO_BODY_COLOR)
            else:
                self._hide("body")
        if self.show_controllers:
            for side, color in PICO_CONTROLLER_COLORS.items():
                controller = payload.controllers.get(side)
                self._render_controller(side, controller, color)
        left = payload.hands.get("left")
        right = payload.hands.get("right")
        left_state = (
            f"ACTIVE {len(HAND_JOINT_NAMES)}"
            if left is not None and left.active and left.positions is not None
            else "active/no pose"
            if left is not None and left.active
            else "inactive"
        )
        right_state = (
            f"ACTIVE {len(HAND_JOINT_NAMES)}"
            if right is not None and right.active and right.positions is not None
            else "active/no pose"
            if right is not None and right.active
            else "inactive"
        )
        self._status.content = (
            "**Pico hands** (topic, no retarget)  \n"
            f"left: `{left_state}`  \n"
            f"right: `{right_state}`  \n"
            f"device stamp: `{escape(str(payload.timestamp_ns))}`"
        )

    def _render_skeleton(self, name: str, hand: HandPayload | None, color: tuple[int, int, int]) -> None:
        if hand is None or not hand.active or hand.positions is None:
            self._hide(name)
            return
        self._render_points(name, hand.positions, color, point_size=0.012)
        self._render_lines(name, hand_bone_segments(hand.positions), color)

    def _render_points(
        self,
        name: str,
        positions: np.ndarray,
        color: tuple[int, int, int],
        *,
        point_size: float,
    ) -> None:
        points = np.asarray(positions, dtype=np.float32)
        colors = np.tile(np.asarray(color, dtype=np.uint8), (len(points), 1))
        handle = self._points.get(name)
        if handle is None:
            handle = self.server.scene.add_point_cloud(
                f"/{name}/points",
                points=points,
                colors=colors,
                point_size=point_size,
            )
            self._points[name] = handle
            return
        handle.points = points
        handle.colors = colors
        handle.visible = True

    def _render_lines(self, name: str, segments: np.ndarray, color: tuple[int, int, int]) -> None:
        if segments.size == 0:
            handle = self._lines.get(name)
            if handle is not None:
                handle.visible = False
            return
        colors = np.tile(np.asarray(color, dtype=np.uint8), (len(segments), 2, 1))
        handle = self._lines.get(name)
        if handle is None:
            handle = self.server.scene.add_line_segments(
                f"/{name}/bones",
                points=segments,
                colors=colors,
                line_width=2.5,
            )
            self._lines[name] = handle
            return
        handle.points = segments
        handle.colors = colors
        handle.visible = True

    def _render_controller(
        self,
        side: str,
        controller: ControllerPayload | None,
        color: tuple[int, int, int],
    ) -> None:
        name = f"controller_{side}"
        handle = self._frames.get(name)
        if controller is None or controller.position is None or controller.quaternion_xyzw is None:
            if handle is not None:
                handle.visible = False
            return
        x, y, z, w = controller.quaternion_xyzw
        if handle is None:
            handle = self.server.scene.add_frame(
                f"/controller/{side}",
                show_axes=True,
                axes_length=0.08,
                axes_radius=0.005,
                origin_radius=0.01,
                origin_color=color,
                position=controller.position,
                wxyz=(w, x, y, z),
            )
            self._frames[name] = handle
            return
        handle.position = controller.position
        handle.wxyz = (w, x, y, z)
        handle.visible = True

    def _hide(self, name: str) -> None:
        for store in (self._points, self._lines):
            handle = store.get(name)
            if handle is not None:
                handle.visible = False

    def close(self) -> None:
        stopper = getattr(self.server, "stop", None)
        if stopper is not None:
            stopper()


def _install_stop_handler(stop_event: threading.Event) -> None:
    def _handle(signum: int, _frame: Any) -> None:
        if stop_event.is_set():
            restore_default_signals()
            signal.raise_signal(signum)
            return
        print(f"\nReceived signal {signum}; shutting down Pico topics…", file=sys.stderr)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle)


@dataclass(frozen=True, slots=True)
class PicoTopicsRunConfig:
    rate_hz: float = 50.0
    publish: bool = True
    view: bool = True
    show_body: bool = False
    show_controllers: bool = False
    view_port: int = DEFAULT_VIEW_PORT
    duration: float = 0.0
    components: tuple[str, ...] = ("body", "controllers", "hands")
    input_fields: Mapping[str, Any] | None = None
    topics: Mapping[str, str] = None
    acquisition_plan: AcquisitionPlan = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if float(self.rate_hz) <= 0:
            raise ValueError("pico topics rate_hz must be positive")
        if int(self.view_port) <= 0 or int(self.view_port) > 65535:
            raise ValueError("pico topics view_port must be in [1, 65535]")
        if float(self.duration) < 0:
            raise ValueError("pico topics duration cannot be negative")
        if not self.publish and not self.view:
            raise ValueError("pico topics require publish and/or view")
        valid = {"body", "controllers", "hands"}
        components = tuple(self.components)
        unknown = set(components) - valid
        if unknown:
            raise ValueError(f"unsupported pico topics components: {sorted(unknown)}")
        if not components:
            raise ValueError("pico topics components cannot be empty")
        plan = AcquisitionPlan.from_input(components, self.input_fields)
        if self.publish:
            required_fields = {
                "body": ("pose",),
                "hands": ("pose", "active"),
                "controllers": (
                    "pose",
                    "trigger",
                    "grip",
                    "axis",
                    "axis_click",
                    "primary",
                    "secondary",
                ),
            }
            missing = [
                f"input.{component}.{name}"
                for component in components
                for name in required_fields[component]
                if not plan.enabled(component, name)
            ]
            if missing:
                raise ValueError(
                    "publishing the selected Pico topic bundle requires: "
                    + ", ".join(missing)
                )
        object.__setattr__(self, "rate_hz", float(self.rate_hz))
        object.__setattr__(self, "view_port", int(self.view_port))
        object.__setattr__(self, "duration", float(self.duration))
        object.__setattr__(self, "components", components)
        object.__setattr__(self, "input_fields", plan.fields)
        object.__setattr__(self, "acquisition_plan", plan)
        object.__setattr__(self, "topics", MappingProxyType(resolve_topic_names(self.topics)))


def load_pico_topics_config(path: str | Path) -> PicoTopicsRunConfig:
    """Load the standalone Pico topic YAML (body / hand / controller)."""

    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - project requires PyYAML
        raise RuntimeError("PyYAML is required to load pico topic config") from exc
    source = Path(path).expanduser().resolve()
    with source.open("r", encoding="utf-8") as stream:
        data: Any = yaml.safe_load(stream)
    if not isinstance(data, Mapping):
        raise ValueError("pico topics config must be a YAML mapping")
    values = dict(data)
    input_cfg = dict(values.pop("input", {}) or {})
    topic_cfg = dict(values.pop("pico_topics", {}) or {})
    if values:
        raise ValueError(f"unsupported pico topics config keys: {sorted(values)}")
    field_blocks = {"body", "controllers", "hands"}
    unknown_input = set(input_cfg) - {
        "source",
        "mode",
        "rate_hz",
        "components",
        "capture",
        *field_blocks,
    }
    if unknown_input:
        raise ValueError(f"unsupported pico topics input options: {sorted(unknown_input)}")
    raw_source = input_cfg.get("source", "pico")
    normalized_source = raw_source.strip().lower() if isinstance(raw_source, str) else None
    if normalized_source not in {"pico", "xrobot"}:
        raise ValueError(
            f"pico topics source must be 'pico' (or legacy 'xrobot'), got {raw_source!r}"
        )
    if "capture" in input_cfg:
        if any(name in input_cfg for name in field_blocks):
            raise ValueError(
                "configure either input.capture or legacy input component blocks, not both"
            )
        from ..config import _parse_input_capture

        active_components, parsed_fields = _parse_input_capture(input_cfg["capture"])
        if "components" in input_cfg:
            explicit_components = tuple(input_cfg["components"])
            if set(explicit_components) != set(active_components):
                raise ValueError(
                    "input.components does not match active components in input.capture: "
                    f"{list(explicit_components)} != {list(active_components)}"
                )
            components = explicit_components
        else:
            components = active_components
        input_fields: Mapping[str, Any] = parsed_fields
    else:
        components = tuple(input_cfg.get("components", ("body", "controllers", "hands")))
        input_fields = {name: input_cfg[name] for name in field_blocks if name in input_cfg}
    unknown_topics = set(topic_cfg) - {
        "publish",
        "view",
        "view_port",
        "show_body",
        "show_controllers",
        "duration",
        "topics",
    }
    if unknown_topics:
        raise ValueError(f"unsupported pico_topics options: {sorted(unknown_topics)}")
    raw_names = topic_cfg.get("topics", {}) or {}
    if not isinstance(raw_names, Mapping):
        raise ValueError("pico_topics.topics must be a mapping")
    return PicoTopicsRunConfig(
        rate_hz=input_cfg.get("rate_hz", 50.0),
        components=components,
        input_fields=input_fields,
        publish=bool(topic_cfg.get("publish", True)),
        view=bool(topic_cfg.get("view", True)),
        view_port=int(topic_cfg.get("view_port", DEFAULT_VIEW_PORT)),
        show_body=bool(topic_cfg.get("show_body", False)),
        show_controllers=bool(topic_cfg.get("show_controllers", False)),
        duration=float(topic_cfg.get("duration", 0.0)),
        topics=dict(raw_names),
    )


def resolve_pico_topics_run_config(args: argparse.Namespace) -> PicoTopicsRunConfig:
    if args.publish_only and args.view_only:
        raise ValueError("use only one of --publish-only and --view-only")
    loaded = (
        load_pico_topics_config(args.config)
        if getattr(args, "config", None)
        else PicoTopicsRunConfig()
    )
    publish, view = loaded.publish, loaded.view
    if args.publish_only:
        publish, view = True, False
    if args.view_only:
        publish, view = False, True
    return replace(
        loaded,
        publish=publish,
        view=view,
        show_body=loaded.show_body or bool(args.show_body),
        show_controllers=loaded.show_controllers or bool(args.show_controllers),
        rate_hz=loaded.rate_hz if args.rate_hz is None else args.rate_hz,
        view_port=loaded.view_port if args.view_port is None else args.view_port,
        duration=loaded.duration if args.duration is None else args.duration,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Publish Pico body/hand/controller tracking on ROS 2 topics and "
            "visualize those streams by subscribing to the same topics."
        )
    )
    parser.add_argument(
        "--config",
        help="standalone Pico topic YAML; default CLI values are used when omitted",
    )
    parser.add_argument("--publish-only", action="store_true", help="publish topics, do not start viser")
    parser.add_argument("--view-only", action="store_true", help="subscribe and visualize, do not open XRobot")
    parser.add_argument("--show-body", action="store_true", help="also draw the 24-point body from /pico/body/poses")
    parser.add_argument(
        "--show-controllers",
        action="store_true",
        help="also draw controller frames from /pico/controller/*/pose",
    )
    parser.add_argument("--rate-hz", type=float, default=None, help="publish / render rate")
    parser.add_argument("--view-port", type=int, default=None, help="viser HTTP port")
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="seconds to run after start; 0 means until Ctrl-C",
    )
    return parser


def _looks_like_teleop_yaml(path: str | Path) -> bool:
    try:
        import yaml
    except ImportError:
        return False
    source = Path(path).expanduser()
    if not source.is_file():
        return False
    with source.open("r", encoding="utf-8") as stream:
        data = yaml.safe_load(stream)
    return isinstance(data, Mapping) and any(
        key in data
        for key in (
            "processing",
            "outputs",
            "safety",
            "supervision",
            "visualization",
            "channels",
            "runtime",
            "deploy",
        )
    )


def main(
    argv: list[str] | None = None,
    *,
    sdk: Any | None = None,
    install_signals: bool = True,
    close_timeout_s: float = 2.0,
    bridge: PicoTopicBridge | None = None,
    viewer: PicoHandViewer | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "config", None) and _looks_like_teleop_yaml(args.config):
        from ..config import load_config
        from ..runner import UnifiedTeleopRunner

        if args.view_only:
            raise ValueError(
                "teleop YAML visualization is in-process; use roboparty_teleop --run "
                "instead of --view-only"
            )
        config = load_config(args.config)
        if args.publish_only:
            visualization = dict(config.visualization or {})
            visualization["enabled"] = False
            config = replace(config, visualization=visualization)
        print(
            "Starting roboparty_teleop Pico path from "
            f"{args.config}. Prefer: python -m roboparty_teleop --config {args.config} --run",
            file=sys.stderr,
        )
        UnifiedTeleopRunner(config, sdk=sdk).run()
        return 0
    config = resolve_pico_topics_run_config(args)
    publish = bool(config.publish)
    subscribe = bool(config.view)
    stop_event = threading.Event()
    if install_signals:
        _install_stop_handler(stop_event)

    source: XRobotPollingSource | None = None
    owns_viewer = viewer is None and subscribe
    if bridge is None:
        bridge = PicoTopicBridge(
            publish=publish, subscribe=subscribe, topics=config.topics
        )
    if owns_viewer:
        viewer = PicoHandViewer(
            port=int(config.view_port),
            show_body=bool(config.show_body),
            show_controllers=bool(config.show_controllers),
        )
    try:
        if publish:
            source = XRobotPollingSource(
                sdk,
                require_body=False,
                emit_without_body=True,
                acquisition_plan=config.acquisition_plan,
            )
            source.start()
        bridge.open()
        if subscribe:
            print(
                f"Pico topic viewer: http://localhost:{int(config.view_port)} "
                f"(body/hand/controller on /pico/*)",
                file=sys.stderr,
            )
        if publish:
            print(
                "Publishing Pico body/hand/controller on /pico/* "
                f"at {float(config.rate_hz):.1f} Hz "
                f"components={list(config.components)}.",
                file=sys.stderr,
            )
        normalizer = XRobotFrameNormalizer()
        selector = FrameSelector(set(config.components), config.acquisition_plan)
        component_tracker = SourceComponentTracker(
            config.components, acquisition_plan=config.acquisition_plan
        )
        period = 1.0 / float(config.rate_hz)
        deadline = None if float(config.duration) <= 0 else time.monotonic() + float(config.duration)
        while not stop_event.is_set():
            started = time.monotonic()
            if source is not None:
                frame = source.poll()
                if frame is not None:
                    changed_components = component_tracker.observe(frame)
                    if changed_components:
                        bridge.publish_payload(
                            payload_from_frame(
                                selector.select(normalizer.normalize(frame))
                            ),
                            components=changed_components,
                        )
            bridge.spin_once(0.0)
            if viewer is not None:
                viewer.render(bridge.snapshot())
            if deadline is not None and time.monotonic() >= deadline:
                break
            remaining = period - (time.monotonic() - started)
            if remaining > 0:
                stop_event.wait(remaining)
    except KeyboardInterrupt:
        print("Interrupted; shutting down Pico topics…", file=sys.stderr)
    finally:
        restore_default_signals()
        if owns_viewer and viewer is not None:
            try:
                viewer.close()
            except Exception:
                pass
        if bridge is not None:
            try:
                bridge.close()
            except Exception:
                pass
        if source is not None:
            run_with_timeout(source.close, timeout_s=close_timeout_s, name="XRobot source close")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
