"""Convert SDK-native XRobot samples into the canonical frame contract."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from typing import Any, Iterable

from .contract import BodyState, ControllerState, HandState, MotionTrackerState, PoseState, TeleopFrame
from .sources import SourceFrame


# OpenXR/XRobot reports Palm before Wrist. The canonical contract deliberately
# uses Wrist as the root so downstream hand and arm processors never need to
# know the vendor ordering.
_XROBOT_HAND_TO_CANONICAL = (1, 0, *range(2, 26))


def _quat_multiply(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    aw, ax, ay, az = a; bw, bx, by, bz = b
    return (aw*bw-ax*bx-ay*by-az*bz, aw*bx+ax*bw+ay*bz-az*by, aw*by-ax*bz+ay*bw+az*bx, aw*bz+ax*by-ay*bx+az*bw)


def xrobot_pose(raw: Iterable[Any], timestamp_ns: int) -> PoseState:
    values = tuple(float(value) for value in raw)
    if len(values) != 7:
        raise ValueError("XRobot pose must contain xyz + xyzw")
    x, y, z, qx, qy, qz, qw = values
    half = math.sqrt(0.5)
    return PoseState((x, -z, y), _quat_multiply((half, half, 0.0, 0.0), (qw, qx, qy, qz)), "xrobot_right_handed", timestamp_ns)


def valid_xrobot_pose(raw: Any) -> bool:
    if raw is None:
        return False
    try:
        values = tuple(float(value) for value in raw)
    except (TypeError, ValueError):
        return False
    if len(values) != 7:
        return False
    return all(math.isfinite(value) for value in values) and sum(value * value for value in values[3:]) > 1e-12


def _unit_value_or_none(raw: Any) -> float | None:
    """An unusable trigger or grip counts as missing, like an unusable pose."""

    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if 0.0 <= value <= 1.0 else None


def xrobot_spatial_vector(raw: Iterable[Any]) -> tuple[float, ...]:
    x, y, z, rx, ry, rz = (float(value) for value in raw)
    return (x, -z, y, rx, -rz, ry)


def _freeze_body_value(value: Any) -> Any:
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_body_value(item) for item in value)
    return value


def _state_value(state: Any, *names: str) -> Any:
    if isinstance(state, Mapping):
        for name in names:
            if name in state:
                return state[name]
        return None
    for name in names:
        if hasattr(state, name):
            return getattr(state, name)
    return None


class XRobotFrameNormalizer:
    def __init__(self) -> None:
        self._sequence = 0
        self._body_fallback_identity: Any = None
        self._body_fallback_timestamp_ns = 0

    def normalize(self, raw: SourceFrame) -> TeleopFrame:
        self._sequence += 1
        timestamp = int(raw.timestamp_ns)
        body_timestamp = int(raw.component_timestamps.get("body", 0))
        if raw.body is not None and body_timestamp == 0:
            # Some SDK builds expose no Body/IMU timestamp. In that case use
            # an opaque host-side observation timestamp which changes only
            # when the Body payload changes; never borrow the device-wide
            # head/controller timestamp for Body freshness.
            identity = _freeze_body_value(raw.body)
            if identity != self._body_fallback_identity:
                self._body_fallback_identity = identity
                self._body_fallback_timestamp_ns = max(
                    self._body_fallback_timestamp_ns + 1,
                    time.monotonic_ns(),
                )
            body_timestamp = self._body_fallback_timestamp_ns
        controller_timestamp = int(raw.component_timestamps.get("controllers", timestamp))
        hand_timestamp = int(raw.component_timestamps.get("hands", timestamp))
        head_timestamp = int(raw.component_timestamps.get("head", timestamp))
        body = None
        # Without a usable body the frame gives no reference; the Supervisor
        # returns to stand if that lasts longer than its limit.
        if raw.body is not None and all(valid_xrobot_pose(pose) for pose in raw.body):
            velocities = tuple(xrobot_spatial_vector(row) for row in raw.velocities) if raw.velocities is not None else None
            accelerations = tuple(xrobot_spatial_vector(row) for row in raw.accelerations) if raw.accelerations is not None else None
            body = BodyState(tuple(xrobot_pose(pose, body_timestamp) for pose in raw.body), body_timestamp, velocities, accelerations, raw.imu_timestamps)
        controllers = {}
        for side, state in raw.controllers.items():
            pose_raw = _state_value(state, "pose")
            controller = ControllerState(
                pose=xrobot_pose(pose_raw, controller_timestamp) if valid_xrobot_pose(pose_raw) else None,
                trigger=_unit_value_or_none(_state_value(state, "trigger")),
                grip=_unit_value_or_none(_state_value(state, "grip")),
                axis=_state_value(state, "axis"),
                primary=_state_value(state, "primary_button", "primary"),
                secondary=_state_value(state, "secondary_button", "secondary"),
                axis_click=_state_value(state, "axis_click"),
            )
            if any(
                getattr(controller, name) is not None
                for name in (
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
        for side, state in raw.hands.items():
            active_raw = _state_value(state, "is_active", "active")
            active = None if active_raw is None else bool(active_raw)
            joints_raw = _state_value(state, "tracking_state", "joints")
            joints = None
            if (
                active is not False
                and joints_raw is not None
                and len(joints_raw) == 26
                and all(valid_xrobot_pose(pose) for pose in joints_raw)
            ):
                joints = tuple(
                    xrobot_pose(joints_raw[index], hand_timestamp)
                    for index in _XROBOT_HAND_TO_CANONICAL
                )
            # A side present with neither field is an explicit unknown state;
            # an omitted side remains absent from the canonical map.
            hands[side] = HandState(joints, active, hand_timestamp)
        headset = xrobot_pose(raw.headset_pose, head_timestamp) if valid_xrobot_pose(raw.headset_pose) else None
        trackers = {}
        for serial, state in (raw.motion_trackers or {}).items():
            pose_raw = _state_value(state, "pose")
            if not valid_xrobot_pose(pose_raw):
                continue
            timestamp_raw = _state_value(state, "timestamp_ns")
            tracker_timestamp = int(timestamp if timestamp_raw is None else timestamp_raw)
            velocity = _state_value(state, "velocity")
            acceleration = _state_value(state, "acceleration")
            trackers[str(serial)] = MotionTrackerState(
                xrobot_pose(pose_raw, tracker_timestamp),
                xrobot_spatial_vector(velocity) if velocity is not None else None,
                xrobot_spatial_vector(acceleration) if acceleration is not None else None,
                tracker_timestamp,
            )
        return TeleopFrame(timestamp_ns=timestamp, body=body, controllers=controllers, hands=hands, headset=headset, motion_trackers=trackers, sequence=self._sequence, received_timestamp_ns=int(raw.received_wall_time_ns or time.time_ns()))


class PNLinkFrameNormalizer:
    """Convert PN-Link canonical world-pose SourceFrames into TeleopFrames."""

    def __init__(self) -> None:
        self._sequence = 0
        self._body_fallback_identity: Any = None
        self._body_fallback_timestamp_ns = 0

    def normalize(self, raw: SourceFrame) -> TeleopFrame:
        self._sequence += 1
        timestamp = int(raw.timestamp_ns)
        body_timestamp = int(raw.component_timestamps.get("body", raw.body_timestamp_ns or 0))
        if raw.body is not None and body_timestamp == 0:
            identity = _freeze_body_value(raw.body)
            if identity != self._body_fallback_identity:
                self._body_fallback_identity = identity
                self._body_fallback_timestamp_ns = max(
                    self._body_fallback_timestamp_ns + 1,
                    time.monotonic_ns(),
                )
            body_timestamp = self._body_fallback_timestamp_ns

        body = None
        if raw.body is not None:
            if not isinstance(raw.body, Mapping):
                raise ValueError("PN-Link SourceFrame.body must be a joint-name mapping")
            joint_names: list[str] = []
            poses: list[PoseState] = []
            for name, pose in raw.body.items():
                if len(pose) != 2:
                    raise ValueError(f"PN-Link joint {name!r} must contain (position, quaternion_wxyz)")
                joint_names.append(str(name))
                poses.append(
                    PoseState(
                        tuple(float(v) for v in pose[0]),
                        tuple(float(v) for v in pose[1]),
                        "pn_canonical",
                        body_timestamp,
                    )
                )
            body = BodyState(tuple(poses), body_timestamp, joint_names=tuple(joint_names))

        hands: dict[str, HandState] = {}
        hand_timestamp = int(raw.component_timestamps.get("hands", timestamp))
        for side, state in (raw.hands or {}).items():
            if side not in ("left", "right"):
                continue
            if isinstance(state, HandState):
                hands[side] = state
            elif isinstance(state, Mapping):
                active_raw = state.get("active", state.get("is_active", True))
                active = None if active_raw is None else bool(active_raw)
                pn_joints = state.get("pn_joints")
                if pn_joints is None:
                    pn_joints = {
                        k: v
                        for k, v in state.items()
                        if k not in ("active", "is_active", "timestamp_ns", "generation")
                    }
                hands[side] = HandState(
                    joints=None,
                    active=active,
                    timestamp_ns=int(state.get("timestamp_ns", hand_timestamp)),
                    pn_joints=pn_joints or None,
                    generation=state.get("generation"),
                )

        return TeleopFrame(
            timestamp_ns=timestamp,
            body=body,
            controllers={},
            hands=hands,
            headset=None,
            motion_trackers={},
            sequence=self._sequence,
            received_timestamp_ns=int(raw.received_wall_time_ns or time.time_ns()),
        )
