"""Detect independently changing fields in an SDK source frame."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:
    from ..acquisition import AcquisitionPlan


_SIDES = ("left", "right")
_MISSING = object()


def _freeze(value: Any) -> Any:
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, Mapping):
        return tuple(
            sorted((str(key), _freeze(item)) for key, item in value.items())
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def body_freshness_key(frame: Any) -> tuple[Any, ...] | None:
    """Return a Body identity which never uses the device-wide timestamp."""

    body = getattr(frame, "body", None)
    if body is None:
        return None
    return (
        int(getattr(frame, "body_timestamp_ns", 0) or 0),
        _freeze(getattr(frame, "imu_timestamps", None)),
        _freeze(body),
    )


def body_clock_from_freshness_key(key: tuple[Any, ...] | None) -> int:
    """Extract the best non-zero device Body clock represented by a key."""

    if key is None:
        return 0
    body_timestamp_ns = int(key[0] or 0)
    if body_timestamp_ns > 0:
        return body_timestamp_ns
    imu_timestamps = key[1]
    if not isinstance(imu_timestamps, tuple):
        return 0
    values: list[int] = []
    for value in imu_timestamps:
        try:
            timestamp_ns = int(value)
        except (TypeError, ValueError):
            continue
        if timestamp_ns > 0:
            values.append(timestamp_ns)
    return max(values, default=0)


def _state_value(state: Any, name: str, default: Any = None) -> Any:
    if isinstance(state, Mapping):
        return state.get(name, default)
    return getattr(state, name, default)


_CONTROLLER_JOY_FIELDS = (
    "trigger",
    "grip",
    "axis",
    "axis_click",
    "primary",
    "secondary",
)


def _controller_field_value(state: Any, field: str) -> Any:
    if field == "primary":
        return _state_value(state, "primary_button", _state_value(state, "primary"))
    if field == "secondary":
        return _state_value(
            state, "secondary_button", _state_value(state, "secondary")
        )
    return _state_value(state, field)


def _controller_joy_identity(
    state: Any, fields: Iterable[str] = _CONTROLLER_JOY_FIELDS
) -> Any:
    if state is None:
        return None
    return _freeze(
        tuple(
            (name, _controller_field_value(state, name)) for name in fields
        )
    )


def _hand_identity(
    state: Any, *, include_pose: bool = True, include_active: bool = True
) -> Any:
    if state is None:
        return None
    active_raw = _state_value(
        state, "is_active", _state_value(state, "active", None)
    )
    active = None if active_raw is None else bool(active_raw)
    if _state_value(state, "pn_joints") is not None:
        # PN-Link announces each sample, so a new timestamp proves new data.
        # PICO getters repeat a cache; there only the content can tell.
        return (("active", active), ("sample", _state_value(state, "timestamp_ns")))
    joints = _state_value(
        state, "tracking_state", _state_value(state, "joints", None)
    )
    identity = []
    if include_active:
        identity.append(("active", active))
    if include_pose:
        # XRobot can retain and mutate an old joint cache after reporting the
        # hand inactive. The explicit inactive state is authoritative.
        identity.append(("pose", None if active is False else _freeze(joints)))
    return tuple(identity)


def _pose_available(value: Any) -> bool:
    if value is None:
        return False
    if hasattr(value, "position") and hasattr(value, "quaternion_wxyz"):
        return True
    try:
        values = tuple(float(item) for item in value)
    except (TypeError, ValueError):
        return False
    return (
        len(values) == 7
        and all(math.isfinite(item) for item in values)
        and sum(item * item for item in values[3:]) > 1e-12
    )


def auxiliary_tracking_changed(
    frame: Any, changed_components: Iterable[str]
) -> bool:
    """Whether a no-Body profile received new usable tracking payload."""

    changed = frozenset(changed_components)
    if "head" in changed and _pose_available(getattr(frame, "headset_pose", None)):
        return True
    hands = getattr(frame, "hands", {}) or {}
    for side in _SIDES:
        if f"hand:{side}" not in changed:
            continue
        state = hands.get(side)
        active_raw = _state_value(
            state, "is_active", _state_value(state, "active", None)
        )
        active = None if active_raw is None else bool(active_raw)
        joints = _state_value(
            state, "tracking_state", _state_value(state, "joints", None)
        )
        try:
            joint_values = () if joints is None else tuple(joints)
        except TypeError:
            joint_values = ()
        if active is True and len(joint_values) == 26 and all(
            _pose_available(pose) for pose in joint_values
        ):
            return True
    controllers = getattr(frame, "controllers", {}) or {}
    for side in _SIDES:
        if f"controller:{side}:pose" in changed and _pose_available(
            _state_value(controllers.get(side), "pose")
        ):
            return True
    if "motion_trackers" in changed:
        trackers = getattr(frame, "motion_trackers", {}) or {}
        return any(
            _pose_available(_state_value(state, "pose"))
            for state in trackers.values()
        )
    return False


class SourceComponentTracker:
    """Return component tokens whose SDK payload changed since the last frame.

    Device-wide timestamps are deliberately excluded from auxiliary identities:
    XRobot shares that timestamp across Head, Hands, and Controllers, so using it
    would make every Body tick look like an update to all three streams.
    """

    def __init__(
        self,
        components: Iterable[str],
        acquisition_plan: AcquisitionPlan | None = None,
    ) -> None:
        self.components = frozenset(components)
        self.acquisition_plan = acquisition_plan
        self._previous: dict[str, Any] | None = None

    def _enabled(self, component: str, field: str) -> bool:
        plan = self.acquisition_plan
        return plan is None or bool(plan.enabled(component, field))

    def _identities(self, frame: Any) -> dict[str, Any]:
        values: dict[str, Any] = {}
        if "body" in self.components and self._enabled("body", "pose"):
            values["body"] = body_freshness_key(frame)
        if "hands" in self.components:
            hands = getattr(frame, "hands", {}) or {}
            include_pose = self._enabled("hands", "pose")
            include_active = self._enabled("hands", "active")
            if include_pose or include_active:
                for side in _SIDES:
                    values[f"hand:{side}"] = _hand_identity(
                        hands.get(side),
                        include_pose=include_pose,
                        include_active=include_active,
                    )
        if "controllers" in self.components:
            controllers = getattr(frame, "controllers", {}) or {}
            pose_enabled = self._enabled("controllers", "pose")
            joy_fields = tuple(
                field
                for field in _CONTROLLER_JOY_FIELDS
                if self._enabled("controllers", field)
            )
            for side in _SIDES:
                state = controllers.get(side)
                if pose_enabled:
                    values[f"controller:{side}:pose"] = _freeze(
                        _state_value(state, "pose")
                    )
                if joy_fields:
                    values[f"controller:{side}:joy"] = _controller_joy_identity(
                        state, joy_fields
                    )
        if "head" in self.components and self._enabled("head", "pose"):
            values["head"] = _freeze(getattr(frame, "headset_pose", None))
        if "motion_trackers" in self.components:
            tracker_fields = tuple(
                field
                for field in ("pose", "velocity", "acceleration")
                if self._enabled("motion_trackers", field)
            )
            if tracker_fields:
                trackers = getattr(frame, "motion_trackers", {}) or {}
                values["motion_trackers"] = _freeze(
                    {
                        str(serial): tuple(
                            (field, _state_value(state, field))
                            for field in tracker_fields
                        )
                        for serial, state in trackers.items()
                    }
                )
        return values

    def observe(self, frame: Any) -> frozenset[str]:
        current = self._identities(frame)
        previous = self._previous
        self._previous = current
        changed = {
            key
            for key, value in current.items()
            if previous is None or previous.get(key, _MISSING) != value
        }
        if any(key.startswith("hand:") for key in changed):
            changed.add("hands")
        if any(key.startswith("controller:") for key in changed):
            changed.add("controllers")
        return frozenset(changed)

    def reset(self) -> None:
        self._previous = None
