"""Canonical, transport-neutral teleoperation frame types."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping, Sequence

STOP_HELD = "Local stop (X) is held"

BODY_JOINT_NAMES = ("Pelvis", "Left_Hip", "Right_Hip", "Spine1", "Left_Knee", "Right_Knee", "Spine2", "Left_Ankle", "Right_Ankle", "Spine3", "Left_Foot", "Right_Foot", "Neck", "Left_Collar", "Right_Collar", "Head", "Left_Shoulder", "Right_Shoulder", "Left_Elbow", "Right_Elbow", "Left_Wrist", "Right_Wrist", "Left_Hand", "Right_Hand")
HAND_JOINT_NAMES = ("Wrist", "Palm", "ThumbMetacarpal", "ThumbProximal", "ThumbDistal", "ThumbTip", "IndexMetacarpal", "IndexProximal", "IndexIntermediate", "IndexDistal", "IndexTip", "MiddleMetacarpal", "MiddleProximal", "MiddleIntermediate", "MiddleDistal", "MiddleTip", "RingMetacarpal", "RingProximal", "RingIntermediate", "RingDistal", "RingTip", "LittleMetacarpal", "LittleProximal", "LittleIntermediate", "LittleDistal", "LittleTip")


class TeleopValidationError(ValueError):
    pass


def _vector(values: Sequence[Any], size: int, name: str) -> tuple[float, ...]:
    if isinstance(values, (str, bytes)) or len(values) != size:
        raise TeleopValidationError(f"{name} must contain exactly {size} values")
    result = tuple(float(value) for value in values)
    if not all(math.isfinite(value) for value in result):
        raise TeleopValidationError(f"{name} contains a non-finite value")
    return result


@dataclass(frozen=True, slots=True)
class PoseState:
    position: tuple[float, float, float]
    quaternion_wxyz: tuple[float, float, float, float]
    frame_id: str = "xrobot_right_handed"
    timestamp_ns: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "position", _vector(self.position, 3, "position"))
        quaternion = _vector(self.quaternion_wxyz, 4, "quaternion_wxyz")
        norm = math.sqrt(sum(value * value for value in quaternion))
        if norm < 1e-8:
            raise TeleopValidationError("quaternion_wxyz must have non-zero norm")
        object.__setattr__(self, "quaternion_wxyz", tuple(value / norm for value in quaternion))
        timestamp = int(self.timestamp_ns)
        if timestamp < 0: raise TeleopValidationError("pose timestamp must be non-negative")
        object.__setattr__(self, "timestamp_ns", timestamp)

    @property
    def pose(self) -> tuple[tuple[float, ...], ...]:
        w, x, y, z = self.quaternion_wxyz
        rotation = ((1 - 2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)), (2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)), (2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)))
        return tuple(tuple(rotation[row]) + (self.position[row],) for row in range(3)) + ((0.0, 0.0, 0.0, 1.0),)


BodyPose = PoseState


@dataclass(frozen=True, slots=True)
class ControllerState:
    pose: PoseState | None = None
    trigger: float | None = None
    grip: float | None = None
    axis: tuple[float, float] | None = None
    primary: bool | None = None
    secondary: bool | None = None
    axis_click: bool | None = None

    def __post_init__(self) -> None:
        if self.pose is not None and not isinstance(self.pose, PoseState):
            raise TeleopValidationError("controller pose must be a PoseState")
        for name in ("trigger", "grip"):
            raw = getattr(self, name)
            if raw is None:
                continue
            value = float(raw)
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise TeleopValidationError(f"{name} must be finite and in [0, 1]")
            object.__setattr__(self, name, value)
        if self.axis is not None:
            object.__setattr__(self, "axis", _vector(self.axis, 2, "axis"))
        for name in ("primary", "secondary", "axis_click"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, bool(value))


@dataclass(frozen=True, slots=True)
class HandState:
    joints: tuple[PoseState, ...] | None = None
    active: bool | None = None
    timestamp_ns: int = 0
    pn_joints: Mapping[str, Any] | None = None
    generation: int | None = None

    def __post_init__(self) -> None:
        if self.joints is not None:
            joints = tuple(self.joints)
            if joints and len(joints) != len(HAND_JOINT_NAMES):
                raise TeleopValidationError("hand must contain 26 joints")
            if not all(isinstance(joint, PoseState) for joint in joints):
                raise TeleopValidationError("hand joints must be PoseState instances")
            object.__setattr__(self, "joints", joints)
        if self.active is not None:
            object.__setattr__(self, "active", bool(self.active))
        timestamp = int(self.timestamp_ns)
        if timestamp < 0: raise TeleopValidationError("hand timestamp must be non-negative")
        object.__setattr__(self, "timestamp_ns", timestamp)
        if self.pn_joints is not None:
            if not isinstance(self.pn_joints, Mapping):
                raise TeleopValidationError("hand pn_joints must be a mapping")
            object.__setattr__(self, "pn_joints", dict(self.pn_joints))
        if self.generation is not None:
            object.__setattr__(self, "generation", int(self.generation))

    @property
    def wrist(self) -> PoseState | None:
        return self.joints[0] if self.joints else None


@dataclass(frozen=True, slots=True)
class MotionTrackerState:
    pose: PoseState
    velocity: tuple[float, ...] | None = None
    acceleration: tuple[float, ...] | None = None
    timestamp_ns: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.pose, PoseState):
            raise TeleopValidationError("motion tracker pose must be a PoseState")
        if self.velocity is not None:
            object.__setattr__(self, "velocity", _vector(self.velocity, 6, "tracker velocity"))
        if self.acceleration is not None:
            object.__setattr__(self, "acceleration", _vector(self.acceleration, 6, "tracker acceleration"))
        timestamp = int(self.timestamp_ns)
        if timestamp < 0: raise TeleopValidationError("tracker timestamp must be non-negative")
        object.__setattr__(self, "timestamp_ns", timestamp)


@dataclass(frozen=True, slots=True)
class BodyState:
    poses: tuple[PoseState, ...]
    timestamp_ns: int
    velocities: tuple[tuple[float, ...], ...] | None = None
    accelerations: tuple[tuple[float, ...], ...] | None = None
    imu_timestamps: tuple[int, ...] | None = None
    joint_names: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        poses = tuple(self.poses)
        if self.joint_names is None:
            expected_count = len(BODY_JOINT_NAMES)
            if len(poses) != expected_count:
                raise TeleopValidationError("body must contain 24 poses")
        else:
            names = tuple(str(name) for name in self.joint_names)
            if not names or len(set(names)) != len(names):
                raise TeleopValidationError("body joint_names must be non-empty and unique")
            if len(poses) != len(names):
                raise TeleopValidationError(
                    f"body must contain {len(names)} poses to match joint_names, got {len(poses)}"
                )
            object.__setattr__(self, "joint_names", names)
            expected_count = len(names)
        if not all(isinstance(pose, PoseState) for pose in poses):
            raise TeleopValidationError("body entries must be PoseState instances")
        object.__setattr__(self, "poses", poses)
        timestamp = int(self.timestamp_ns)
        if timestamp < 0: raise TeleopValidationError("body timestamp must be non-negative")
        object.__setattr__(self, "timestamp_ns", timestamp)
        for attr in ("velocities", "accelerations"):
            value = getattr(self, attr)
            if value is not None:
                rows = tuple(_vector(row, 6, attr) for row in value)
                if len(rows) != expected_count:
                    raise TeleopValidationError(f"{attr} must contain {expected_count} rows")
                object.__setattr__(self, attr, rows)
        if self.imu_timestamps is not None:
            values = tuple(int(value) for value in self.imu_timestamps)
            if len(values) != expected_count:
                raise TeleopValidationError(f"imu_timestamps must contain {expected_count} values")
            if any(value < 0 for value in values): raise TeleopValidationError("imu_timestamps must be non-negative")
            object.__setattr__(self, "imu_timestamps", values)

    def to_named_pose_dict(self) -> dict[str, list[list[float]]]:
        names = BODY_JOINT_NAMES if self.joint_names is None else self.joint_names
        return {name: [list(pose.position), list(pose.quaternion_wxyz)] for name, pose in zip(names, self.poses)}

    def __len__(self) -> int:
        return len(self.poses)

    def pose(self, name: str) -> PoseState:
        names = BODY_JOINT_NAMES if self.joint_names is None else self.joint_names
        return self.poses[names.index(name)]

    @property
    def root_position(self):
        return self.poses[0].position

    @property
    def root_orientation(self):
        return self.poses[0].quaternion_wxyz


@dataclass(frozen=True, slots=True)
class TeleopFrame:
    timestamp_ns: int
    body: BodyState | tuple[PoseState, ...] | None = None
    controllers: Mapping[str, ControllerState] = field(default_factory=dict)
    hands: Mapping[str, HandState] = field(default_factory=dict)
    headset: PoseState | None = None
    motion_trackers: Mapping[str, MotionTrackerState] = field(default_factory=dict)
    sequence: int | None = None
    received_timestamp_ns: int | None = None

    def __post_init__(self) -> None:
        timestamp = int(self.timestamp_ns)
        if timestamp < 0:
            raise TeleopValidationError("timestamp_ns must be non-negative")
        object.__setattr__(self, "timestamp_ns", timestamp)
        if self.sequence is not None:
            sequence = int(self.sequence)
            if sequence < 0:
                raise TeleopValidationError("sequence must be non-negative")
            object.__setattr__(self, "sequence", sequence)
        if self.received_timestamp_ns is not None:
            received = int(self.received_timestamp_ns)
            if received < 0:
                raise TeleopValidationError("received_timestamp_ns must be non-negative")
            object.__setattr__(self, "received_timestamp_ns", received)
        if self.body is not None and not isinstance(self.body, BodyState):
            object.__setattr__(self, "body", BodyState(tuple(self.body), timestamp))
        for name, values in (("controllers", self.controllers), ("hands", self.hands), ("motion_trackers", self.motion_trackers)):
            normalized = dict(values)
            unknown = set(normalized) - {"left", "right"} if name != "motion_trackers" else set()
            if unknown:
                raise TeleopValidationError(f"unknown {name}: {sorted(unknown)}")
            expected = {"controllers": ControllerState, "hands": HandState, "motion_trackers": MotionTrackerState}[name]
            if not all(isinstance(value, expected) for value in normalized.values()):
                raise TeleopValidationError(f"{name} values must be {expected.__name__}")
            object.__setattr__(self, name, normalized)

    @property
    def sequence_id(self) -> int:
        return self.sequence or 0

    @property
    def source_timestamp_ns(self) -> int:
        return self.timestamp_ns

    def wrist(self, side: str, source: str = "auto") -> PoseState | None:
        if side not in {"left", "right"} or source not in {"auto", "controller", "hand", "body"}:
            raise ValueError("invalid wrist side or source")
        body_name = "Left_Wrist" if side == "left" else "Right_Wrist"
        controller = self.controllers.get(side)
        if source in {"auto", "controller"} and controller is not None and controller.pose is not None:
            return controller.pose
        hand = self.hands.get(side)
        if (
            source in {"auto", "hand"}
            and hand is not None
            and hand.active is True
            and hand.wrist is not None
        ):
            return hand.wrist
        if source in {"auto", "body"} and self.body is not None:
            names = BODY_JOINT_NAMES if self.body.joint_names is None else self.body.joint_names
            if body_name in names:
                return self.body.pose(body_name)
            pn_name = "LeftHand" if side == "left" else "RightHand"
            if pn_name in names:
                return self.body.pose(pn_name)
        return None

    @property
    def left_wrist(self):
        return self.wrist("left")

    @property
    def right_wrist(self):
        return self.wrist("right")

    @property
    def available_components(self) -> frozenset[str]:
        available = set()
        if self.headset is not None: available.add("head")
        if self.controllers: available.add("controllers")
        if self.hands: available.add("hands")
        if self.body is not None: available.add("body")
        if self.motion_trackers: available.add("motion_trackers")
        if self.left_wrist is not None: available.add("left_wrist")
        if self.right_wrist is not None: available.add("right_wrist")
        return frozenset(available)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "TeleopFrame":
        timestamp = int(data["timestamp_ns"])

        def pose(values: Mapping[str, Any], default_timestamp: int = timestamp) -> PoseState:
            if not isinstance(values, Mapping):
                raise TeleopValidationError("pose must be a mapping")
            return PoseState(
                values["position"], values.get("quaternion_wxyz", values.get("quaternion")),
                values.get("frame_id", "xrobot_right_handed"),
                values.get("timestamp_ns", default_timestamp),
            )

        body_raw = data.get("body")
        body = None
        if body_raw is not None:
            body_values = body_raw.get("poses", ()) if isinstance(body_raw, Mapping) else body_raw
            body_timestamp = body_raw.get("timestamp_ns", timestamp) if isinstance(body_raw, Mapping) else timestamp
            body = BodyState(
                tuple(pose(item, body_timestamp) for item in body_values), body_timestamp,
                body_raw.get("velocities") if isinstance(body_raw, Mapping) else None,
                body_raw.get("accelerations") if isinstance(body_raw, Mapping) else None,
                body_raw.get("imu_timestamps") if isinstance(body_raw, Mapping) else None,
            )
        controllers = {}
        for side, values in data.get("controllers", {}).items():
            values = dict(values)
            if values.get("pose") is not None:
                values["pose"] = pose(values["pose"])
            controller = ControllerState(**values)
            if any(
                getattr(controller, field) is not None
                for field in (
                    "pose",
                    "trigger",
                    "grip",
                    "axis",
                    "primary",
                    "secondary",
                    "axis_click",
                )
            ):
                controllers[side] = controller
        hands = {}
        for side, values in data.get("hands", {}).items():
            joints_raw = values.get("joints") if "joints" in values else None
            active_raw = values.get("active") if "active" in values else None
            hands[side] = HandState(
                None
                if joints_raw is None
                else tuple(
                    pose(item, values.get("timestamp_ns", timestamp))
                    for item in joints_raw
                ),
                None if active_raw is None else bool(active_raw),
                values.get("timestamp_ns", timestamp),
            )
        trackers = {}
        for name, values in data.get("motion_trackers", {}).items():
            if values.get("pose") is None:
                continue
            tracker_timestamp = values.get("timestamp_ns", timestamp)
            trackers[name] = MotionTrackerState(
                pose(values["pose"], tracker_timestamp), values.get("velocity"),
                values.get("acceleration"), tracker_timestamp,
            )
        headset = pose(data["headset"]) if data.get("headset") is not None else None
        return cls(
            timestamp_ns=timestamp, body=body, controllers=controllers, hands=hands,
            headset=headset, motion_trackers=trackers, sequence=data.get("sequence"),
            received_timestamp_ns=data.get("received_timestamp_ns"),
        )
