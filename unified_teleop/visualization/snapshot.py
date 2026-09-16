"""Immutable, transport-neutral snapshots consumed by visualization workers."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from types import MappingProxyType
from typing import Any, Mapping

from ..contract import HAND_JOINT_NAMES


BodyPoses = Mapping[str, tuple[tuple[float, float, float], tuple[float, float, float, float]]]


def _pose_map(values: Mapping[str, Any] | None, field_name: str) -> dict[str, tuple[tuple[float, float, float], tuple[float, float, float, float]]]:
    result = {}
    for name, value in (values or {}).items():
        if hasattr(value, "position") and hasattr(value, "quaternion_wxyz"):
            position, quaternion = value.position, value.quaternion_wxyz
        else:
            position, quaternion = value
        position = tuple(float(item) for item in position)
        quaternion = tuple(float(item) for item in quaternion)
        if len(position) != 3 or len(quaternion) != 4:
            raise ValueError(f"{field_name}[{name!r}] must contain xyz and wxyz")
        if not all(math.isfinite(item) for item in position + quaternion):
            raise ValueError(f"{field_name}[{name!r}] contains non-finite values")
        result[str(name)] = (position, quaternion)
    return result


def _matrix(values: Any, rows: int, columns: int, field_name: str) -> tuple[tuple[float, ...], ...]:
    matrix = tuple(tuple(float(item) for item in row) for row in values)
    if len(matrix) != rows or any(len(row) != columns for row in matrix):
        raise ValueError(f"{field_name} must have shape [{rows}, {columns}]")
    if not all(math.isfinite(item) for row in matrix for item in row):
        raise ValueError(f"{field_name} contains non-finite values")
    return matrix


def controllers_from_frame(frame: Any) -> dict[str, tuple[tuple[float, float, float], tuple[float, float, float, float]]]:
    """Copy controller poses from a selected TeleopFrame."""

    controllers: dict[str, tuple[tuple[float, float, float], tuple[float, float, float, float]]] = {}
    raw = getattr(frame, "controllers", None) or {}
    for side in ("left", "right"):
        controller = raw.get(side)
        pose = getattr(controller, "pose", None) if controller is not None else None
        if pose is None:
            continue
        if hasattr(pose, "position") and hasattr(pose, "quaternion_wxyz"):
            controllers[side] = (pose.position, pose.quaternion_wxyz)
        else:
            controllers[side] = pose
    return controllers


def hands_from_frame(frame: Any) -> dict[str, BodyPoses]:
    """Copy active 26-joint Pico hands from a selected TeleopFrame."""

    hands: dict[str, BodyPoses] = {}
    raw = getattr(frame, "hands", None) or {}
    for side in ("left", "right"):
        hand = raw.get(side)
        if hand is None or not bool(getattr(hand, "active", False)):
            continue
        joints = tuple(getattr(hand, "joints", ()) or ())
        if len(joints) != len(HAND_JOINT_NAMES):
            continue
        poses = {}
        for name, joint in zip(HAND_JOINT_NAMES, joints):
            if hasattr(joint, "position") and hasattr(joint, "quaternion_wxyz"):
                poses[name] = (joint.position, joint.quaternion_wxyz)
            else:
                poses[name] = joint
        hands[side] = poses
    return hands


@dataclass(frozen=True, slots=True)
class VisualizationSnapshot:
    sequence_id: int
    source_timestamp_ns: int
    robot_qpos: tuple[float, ...] = ()
    robot_body_names: tuple[str, ...] = ()
    robot_body_position: tuple[tuple[float, float, float], ...] = ()
    robot_body_orientation: tuple[tuple[float, float, float, float], ...] = ()
    normalized_body: BodyPoses = field(default_factory=dict)
    scaled_body: BodyPoses = field(default_factory=dict)
    hands: Mapping[str, BodyPoses] = field(default_factory=dict)
    controllers: BodyPoses = field(default_factory=dict)
    armed: bool = False

    def __post_init__(self) -> None:
        sequence_id, timestamp = int(self.sequence_id), int(self.source_timestamp_ns)
        if sequence_id < 0 or timestamp < 0:
            raise ValueError("visualization sequence and timestamp must be non-negative")
        object.__setattr__(self, "sequence_id", sequence_id)
        object.__setattr__(self, "source_timestamp_ns", timestamp)
        object.__setattr__(self, "normalized_body", MappingProxyType(_pose_map(self.normalized_body, "normalized_body")))
        object.__setattr__(self, "scaled_body", MappingProxyType(_pose_map(self.scaled_body, "scaled_body")))
        unknown_hands = set(self.hands or ()) - {"left", "right"}
        if unknown_hands:
            raise ValueError(f"hands contains unknown sides: {sorted(unknown_hands)}")
        normalized_hands = {}
        for side, poses in (self.hands or {}).items():
            mapped = _pose_map(poses, f"hands[{side}]")
            if mapped and set(mapped) != set(HAND_JOINT_NAMES):
                raise ValueError(f"hands[{side}] must contain exactly the 26 Pico hand joints")
            if mapped:
                normalized_hands[side] = MappingProxyType(mapped)
        object.__setattr__(self, "hands", MappingProxyType(normalized_hands))
        unknown_controllers = set(self.controllers or ()) - {"left", "right"}
        if unknown_controllers:
            raise ValueError(f"controllers contains unknown sides: {sorted(unknown_controllers)}")
        object.__setattr__(
            self,
            "controllers",
            MappingProxyType(_pose_map(self.controllers, "controllers")),
        )
        qpos = tuple(float(value) for value in self.robot_qpos)
        body_names = tuple(str(name) for name in self.robot_body_names)
        body_position = self.robot_body_position
        body_orientation = self.robot_body_orientation
        if not qpos:
            if body_names or body_position or body_orientation:
                raise ValueError("robot body fields require robot_qpos")
            object.__setattr__(self, "robot_qpos", ())
            object.__setattr__(self, "robot_body_names", ())
            object.__setattr__(self, "robot_body_position", ())
            object.__setattr__(self, "robot_body_orientation", ())
            return
        if len(qpos) not in {31, 35}:
            raise ValueError("robot_qpos must contain 31 (24-DoF) or 35 (28-DoF) values")
        if not all(math.isfinite(value) for value in qpos):
            raise ValueError("robot_qpos contains non-finite values")
        object.__setattr__(self, "robot_qpos", qpos)
        if not body_names:
            if body_position or body_orientation:
                raise ValueError("robot body arrays require robot_body_names")
            object.__setattr__(self, "robot_body_names", ())
            object.__setattr__(self, "robot_body_position", ())
            object.__setattr__(self, "robot_body_orientation", ())
            return
        expected_bodies = 27 if len(qpos) == 31 else 31
        if len(body_names) != expected_bodies or any(not name for name in body_names):
            raise ValueError(
                f"robot_body_names must contain exactly {expected_bodies} non-empty names"
            )
        if len(set(body_names)) != len(body_names):
            raise ValueError("robot_body_names contains duplicates")
        object.__setattr__(self, "robot_body_names", body_names)
        object.__setattr__(self, "robot_body_position", _matrix(body_position, expected_bodies, 3, "robot_body_position"))
        object.__setattr__(self, "robot_body_orientation", _matrix(body_orientation, expected_bodies, 4, "robot_body_orientation"))

    @classmethod
    def from_rp1(
        cls,
        frame: Any,
        reference: Any,
        *,
        scaled_body: Mapping[str, Any] | None = None,
        armed: bool = False,
    ) -> "VisualizationSnapshot":
        body = getattr(frame, "body", None)
        normalized = body.to_named_pose_dict() if body is not None else {}
        def tuple_or_empty(value: Any) -> tuple[Any, ...]:
            return () if value is None else tuple(value)

        root_position = tuple_or_empty(getattr(reference, "root_position", None))
        root_orientation = tuple_or_empty(getattr(reference, "root_orientation", None))
        joint_position = tuple_or_empty(getattr(reference, "joint_position", None))
        metadata = dict(getattr(reference, "metadata", {}) or {})
        body_names = metadata.get("body_names")
        body_position = getattr(reference, "body_position", None)
        body_orientation = getattr(reference, "body_orientation", None)
        if body_names is None or body_position is None or body_orientation is None:
            raise ValueError(
                "RP1 visualization requires FK body_names, body_position, and body_orientation"
            )
        return cls(
            sequence_id=getattr(reference, "sequence_id", getattr(frame, "sequence_id", 0)),
            source_timestamp_ns=getattr(reference, "source_timestamp_ns", getattr(frame, "source_timestamp_ns", 0)),
            robot_qpos=root_position + root_orientation + joint_position,
            robot_body_names=tuple(body_names),
            robot_body_position=body_position,
            robot_body_orientation=body_orientation,
            normalized_body=normalized,
            scaled_body=scaled_body or {},
            hands=hands_from_frame(frame),
            controllers=controllers_from_frame(frame),
            armed=armed,
        )

    @classmethod
    def from_pico_frame(cls, frame: Any, *, armed: bool = False) -> "VisualizationSnapshot":
        """Build a robot-free snapshot from a selected Pico TeleopFrame."""

        body = getattr(frame, "body", None)
        normalized = body.to_named_pose_dict() if body is not None else {}
        return cls(
            sequence_id=getattr(frame, "sequence_id", 0),
            source_timestamp_ns=getattr(
                frame, "source_timestamp_ns", getattr(frame, "timestamp_ns", 0)
            ),
            normalized_body=normalized,
            hands=hands_from_frame(frame),
            controllers=controllers_from_frame(frame),
            armed=armed,
        )
