"""Polling adapter for the official ``xrobotoolkit_sdk`` Python binding."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import math
import time
from typing import Any

from ..acquisition import AcquisitionPlan
from .base import Source, SourceFrame
from .body_fields import OptionalBodyFieldFilter, SourceFieldDiagnostics


_ALL_COMPONENTS = ("head", "controllers", "hands", "body", "motion_trackers")
_MISSING = object()


def _vector_error(value: Any, size: int) -> str | None:
    if value is None:
        return "not provided"
    if isinstance(value, (str, bytes, Mapping)):
        return "not an array"
    try:
        if len(value) != size:
            return f"expected {size} values"
        if not all(math.isfinite(float(item)) for item in value):
            return "contains a non-finite value"
    except (TypeError, ValueError, OverflowError):
        return "contains malformed values"
    return None


def _pose_error(value: Any) -> str | None:
    error = _vector_error(value, 7)
    if error is not None:
        return error
    try:
        if sum(float(item) ** 2 for item in value[3:]) <= 1e-12:
            return "contains a zero-norm quaternion"
    except (TypeError, ValueError, OverflowError):
        return "contains malformed values"
    return None


def _pose_rows_error(value: Any, rows: int) -> str | None:
    if value is None:
        return "not provided"
    if isinstance(value, (str, bytes, Mapping)):
        return "not an array"
    try:
        if len(value) != rows:
            return f"expected {rows} poses"
        for pose in value:
            error = _pose_error(pose)
            if error is not None:
                return error
    except (TypeError, ValueError, OverflowError):
        return "contains malformed values"
    return None


def _unit_scalar_error(value: Any) -> str | None:
    if value is None:
        return "not provided"
    if isinstance(value, (str, bytes)):
        return "not a numeric scalar"
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return "not a numeric scalar"
    if not math.isfinite(numeric) or not 0.0 <= numeric <= 1.0:
        return "expected a finite value in [0, 1]"
    return None


def _button_error(value: Any) -> str | None:
    if value is None or isinstance(value, (str, bytes)):
        return "not provided as a boolean"
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return "not provided as a boolean"
    if not math.isfinite(numeric) or numeric not in (0.0, 1.0):
        return "expected false/true or 0/1"
    return None


def _array_container_error(value: Any) -> str | None:
    if value is None:
        return "not provided"
    if isinstance(value, (str, bytes, Mapping)):
        return "not an array"
    try:
        len(value)
    except TypeError:
        return "not an array"
    return None


def _timestamp_rows_error(value: Any, rows: int) -> str | None:
    if value is None:
        return "not provided"
    if isinstance(value, (str, bytes, Mapping)):
        return "not an array"
    try:
        if len(value) != rows:
            return f"expected {rows} timestamps"
        timestamps = tuple(int(item) for item in value)
    except (TypeError, ValueError, OverflowError):
        return "contains malformed timestamps"
    if any(item < 0 for item in timestamps):
        return "contains a negative timestamp"
    return None


class XRobotPollingSource(Source):
    """Read XRobot's cached tracking state through its public getter API.

    ``sdk`` is injectable so tests do not need the native binding or a running
    XRoboToolkit PC Service. If omitted, the official module is imported lazily.
    """

    def __init__(
        self,
        sdk: Any | None = None,
        *,
        require_body: bool = True,
        emit_without_body: bool = False,
        read_body_pose: bool = True,
        read_body_velocity: bool = True,
        read_body_acceleration: bool = True,
        acquisition_plan: AcquisitionPlan | None = None,
    ) -> None:
        self._sdk = sdk
        self.require_body = bool(require_body)
        self.emit_without_body = bool(emit_without_body)
        self._legacy_acquisition = acquisition_plan is None
        if acquisition_plan is None:
            legacy_pose = bool(read_body_pose)
            legacy_velocity = bool(read_body_velocity)
            legacy_acceleration = bool(read_body_acceleration)
            if self.require_body and not legacy_pose:
                raise ValueError("require_body=True requires read_body_pose=True")
            if not legacy_pose and (legacy_velocity or legacy_acceleration):
                raise ValueError(
                    "Body velocity/acceleration require read_body_pose=True"
                )
            legacy_components = tuple(
                component
                for component in _ALL_COMPONENTS
                if component != "body" or legacy_pose
            )
            legacy_fields = (
                {
                    "body": {
                        "pose": legacy_pose,
                        "velocity": legacy_velocity,
                        "acceleration": legacy_acceleration,
                    }
                }
                if legacy_pose
                else None
            )
            acquisition_plan = AcquisitionPlan.from_input(
                legacy_components,
                legacy_fields,
            )
        self.acquisition_plan = acquisition_plan
        self.read_body_pose = acquisition_plan.enabled("body", "pose")
        read_body_velocity = acquisition_plan.enabled("body", "velocity")
        read_body_acceleration = acquisition_plan.enabled("body", "acceleration")
        if self.require_body and not self.read_body_pose:
            raise ValueError("require_body=True requires read_body_pose=True")
        if not self.read_body_pose and (read_body_velocity or read_body_acceleration):
            raise ValueError("Body velocity/acceleration require read_body_pose=True")
        self._body_fields = OptionalBodyFieldFilter(
            velocity=read_body_velocity,
            acceleration=read_body_acceleration,
        )
        self._field_diagnostics = SourceFieldDiagnostics(
            enabled=not self._legacy_acquisition
        )
        self._started = False

    @property
    def sdk(self) -> Any:
        if self._sdk is None:
            try:
                import xrobotoolkit_sdk as sdk
            except ImportError as exc:  # pragma: no cover - environment-specific
                raise ImportError(
                    "xrobotoolkit_sdk is required; pass an injected sdk for tests"
                ) from exc
            self._sdk = sdk
        return self._sdk

    def start(self) -> None:
        if not self._started:
            self.sdk.init()
            self._started = True

    def poll(self) -> SourceFrame | None:
        if not self._started:
            raise RuntimeError("source must be started before polling")
        body_available = self._body_is_available() if self.read_body_pose else False
        if self.require_body and not body_available and not self.emit_without_body:
            return None
        tracking_timestamp_ns = self._metadata_timestamp(
            "get_time_stamp_ns", "Tracking timestamp"
        )
        if body_available:
            (
                poses,
                velocities,
                accelerations,
                imu_timestamps,
                body_timestamp_ns,
            ) = self._coherent_body()
            if poses is None:
                body_available = False
                velocities = accelerations = imu_timestamps = None
                body_timestamp_ns = 0
        else:
            poses = velocities = accelerations = imu_timestamps = None
            body_timestamp_ns = 0
        if self.require_body and not body_available and not self.emit_without_body:
            return None
        # Capture after the coherent Body read: a cache updated during getters
        # must not be compared against a host time from before that update.
        received_wall_time_ns = time.time_ns()
        timestamp_ns = tracking_timestamp_ns or body_timestamp_ns
        body_component_timestamp_ns = body_timestamp_ns
        if not body_component_timestamp_ns and imu_timestamps is not None:
            body_component_timestamp_ns = max(
                (int(value) for value in imu_timestamps), default=0
            )
        controllers = (
            self._controllers()
            if "controllers" in self.acquisition_plan.components
            else {}
        )
        hands = (
            self._hands() if "hands" in self.acquisition_plan.components else {}
        )
        headset_pose = None
        if self.acquisition_plan.enabled("head", "pose"):
            value = self._requested_get(
                "get_headset_pose", "Head pose", _pose_error, legacy_default=None
            )
            if value is not _MISSING:
                headset_pose = value
        motion_trackers = (
            self._motion_trackers()
            if "motion_trackers" in self.acquisition_plan.components
            else {}
        )
        component_timestamps = {}
        for component in ("head", "controllers", "hands"):
            if component in self.acquisition_plan.components:
                component_timestamps[component] = tracking_timestamp_ns or timestamp_ns
        if "body" in self.acquisition_plan.components or self._legacy_acquisition:
            component_timestamps["body"] = body_component_timestamp_ns
        return SourceFrame(
            timestamp_ns=timestamp_ns,
            body_timestamp_ns=body_timestamp_ns,
            body=poses,
            controllers=controllers,
            hands=hands,
            headset_pose=headset_pose,
            velocities=velocities,
            accelerations=accelerations,
            imu_timestamps=imu_timestamps,
            motion_trackers=motion_trackers,
            component_timestamps=component_timestamps,
            received_monotonic_ns=time.monotonic_ns(),
            received_wall_time_ns=received_wall_time_ns,
        )

    def close(self) -> None:
        if self._started:
            try:
                close = getattr(self.sdk, "close", None)
                if close is not None:
                    close()
            finally:
                self._started = False

    def _metadata_get(self, name: str, label: str, default: Any) -> Any:
        getter = getattr(self.sdk, name, None)
        if getter is None:
            self._field_diagnostics.unavailable(
                label, f"SDK has no {name}()", action="using fallback metadata"
            )
            return default
        try:
            return getter()
        except Exception as exc:
            self._field_diagnostics.unavailable(
                label,
                f"{name}() raised {type(exc).__name__}",
                action="using fallback metadata",
            )
            return default

    def _metadata_timestamp(
        self, getter_name: str, label: str, default: int = 0
    ) -> int:
        raw = self._metadata_get(getter_name, label, default)
        try:
            timestamp = int(raw or default)
        except (TypeError, ValueError, OverflowError):
            timestamp = -1
        if timestamp < 0:
            self._field_diagnostics.unavailable(
                label,
                "expected a non-negative integer",
                action=f"using timestamp_ns={default}",
            )
            return default
        return timestamp

    def _body_is_available(self) -> bool:
        raw = self._metadata_get(
            "is_body_data_available", "Body availability", False
        )
        try:
            return bool(raw)
        except Exception as exc:
            self._field_diagnostics.unavailable(
                "Body availability",
                f"value conversion raised {type(exc).__name__}",
                action="treating Body as unavailable",
            )
            return False

    def _requested_get(
        self,
        getter_name: str,
        label: str,
        validator: Callable[[Any], str | None] | None = None,
        *,
        legacy_default: Any = _MISSING,
    ) -> Any:
        getter = getattr(self.sdk, getter_name, None)
        if getter is None:
            self._field_diagnostics.unavailable(
                label, f"SDK has no {getter_name}()"
            )
            return legacy_default if self._legacy_acquisition else _MISSING
        try:
            value = getter()
        except Exception as exc:
            self._field_diagnostics.unavailable(
                label, f"{getter_name}() raised {type(exc).__name__}"
            )
            return legacy_default if self._legacy_acquisition else _MISSING
        error = (
            validator(value)
            if validator is not None and not self._legacy_acquisition
            else None
        )
        if error is not None:
            self._field_diagnostics.unavailable(label, error)
            return _MISSING
        return value

    def _coherent_body(self) -> tuple[Any, Any, Any, Any, int]:
        for _ in range(3):
            before = self._body_timestamp()
            poses = (
                self._requested_get(
                    "get_body_joints_pose",
                    "Body pose",
                    lambda value: _pose_rows_error(value, 24),
                    legacy_default=None,
                )
                if self.read_body_pose
                else None
            )
            if poses is _MISSING:
                poses = None
            velocities = self._read_optional_body_field(
                "velocity", "get_body_joints_velocity"
            )
            accelerations = self._read_optional_body_field(
                "acceleration", "get_body_joints_acceleration"
            )
            imu_timestamps = self._body_imu_timestamps()
            after = self._body_timestamp()
            if before == after:
                return poses, velocities, accelerations, imu_timestamps, after
        raise RuntimeError("could not read a coherent XRobot body frame after 3 attempts")

    def _body_timestamp(self) -> int:
        return self._metadata_timestamp(
            "get_body_timestamp_ns", "Body timestamp"
        )

    def _body_imu_timestamps(self) -> Any:
        value = self._metadata_get(
            "get_body_joints_timestamp", "Body IMU timestamps", None
        )
        error = _timestamp_rows_error(value, 24)
        if error is not None:
            self._field_diagnostics.unavailable(
                "Body IMU timestamps",
                error,
                action="continuing without IMU timestamps",
            )
            return None
        return value

    def _read_optional_body_field(self, field: str, getter_name: str) -> Any:
        if not self._body_fields.enabled(field):
            return None
        getter = getattr(self.sdk, getter_name, None)
        if getter is None:
            self._body_fields.unavailable(field, f"SDK has no {getter_name}()")
            return None
        try:
            value = getter()
        except Exception as exc:
            self._body_fields.unavailable(
                field, f"{getter_name}() raised {type(exc).__name__}"
            )
            return None
        return self._body_fields.select(field, value)

    def _controllers(self) -> dict[str, Any]:
        getters = {
            "left": {
                "pose": "get_left_controller_pose",
                "trigger": "get_left_trigger",
                "grip": "get_left_grip",
                "axis": "get_left_axis",
                "axis_click": "get_left_axis_click",
                "primary": "get_X_button",
                "secondary": "get_Y_button",
            },
            "right": {
                "pose": "get_right_controller_pose",
                "trigger": "get_right_trigger",
                "grip": "get_right_grip",
                "axis": "get_right_axis",
                "axis_click": "get_right_axis_click",
                "primary": "get_A_button",
                "secondary": "get_B_button",
            },
        }
        validators = {
            "pose": _pose_error,
            "trigger": _unit_scalar_error,
            "grip": _unit_scalar_error,
            "axis": lambda value: _vector_error(value, 2),
            "axis_click": _button_error,
            "primary": _button_error,
            "secondary": _button_error,
        }
        raw_names = {
            "primary": "primary_button",
            "secondary": "secondary_button",
        }
        controllers: dict[str, Any] = {}
        for side, side_getters in getters.items():
            state = {}
            for field, getter_name in side_getters.items():
                if not self.acquisition_plan.enabled("controllers", field):
                    continue
                value = self._requested_get(
                    getter_name,
                    f"Controller {side}.{field}",
                    validators[field],
                    legacy_default={
                        "pose": None,
                        "trigger": 0.0,
                        "grip": 0.0,
                        "axis": (0.0, 0.0),
                        "axis_click": False,
                        "primary": False,
                        "secondary": False,
                    }[field],
                )
                if value is not _MISSING:
                    state[raw_names.get(field, field)] = value
            if state:
                controllers[side] = state
        return controllers

    def _hands(self) -> dict[str, Any]:
        hands: dict[str, Any] = {}
        for side in ("left", "right"):
            if not self.acquisition_plan.enabled("hands", "active"):
                continue
            active = self._requested_get(
                f"get_{side}_hand_is_active",
                f"Hand {side}.active",
                _button_error,
                legacy_default=False,
            )
            if active is _MISSING:
                continue
            state = {"is_active": active}
            if bool(active) and self.acquisition_plan.enabled("hands", "pose"):
                poses = self._requested_get(
                    f"get_{side}_hand_tracking_state",
                    f"Hand {side}.pose",
                    lambda value: _pose_rows_error(value, 26),
                )
                if poses is not _MISSING:
                    state["tracking_state"] = poses
            hands[side] = state
        return hands

    def _motion_trackers(self) -> dict[str, Any]:
        count_raw = self._requested_get(
            "num_motion_data_available",
            "Motion tracker count",
            legacy_default=0,
        )
        if count_raw is _MISSING:
            return {}
        try:
            count = int(count_raw or 0)
        except (TypeError, ValueError, OverflowError):
            self._field_diagnostics.unavailable(
                "Motion tracker count", "expected a non-negative integer"
            )
            return {}
        if count < 0:
            self._field_diagnostics.unavailable(
                "Motion tracker count", "expected a non-negative integer"
            )
            return {}
        if count == 0:
            return {}
        poses = self._requested_get(
            "get_motion_tracker_pose",
            "Motion tracker pose",
            _array_container_error,
        )
        if poses is _MISSING:
            return {}
        velocities = self._tracker_optional_rows("velocity", count)
        accelerations = self._tracker_optional_rows("acceleration", count)
        serials = self._metadata_get(
            "get_motion_tracker_serial_numbers",
            "Motion tracker serial numbers",
            (),
        ) or ()
        if _array_container_error(serials) is not None:
            self._field_diagnostics.unavailable(
                "Motion tracker serial numbers",
                "not an array",
                action="using numeric tracker identifiers",
            )
            serials = ()
        timestamp = self._metadata_timestamp(
            "get_motion_timestamp_ns", "Motion tracker timestamp"
        )
        trackers = {}
        for index in range(count):
            if index >= len(poses):
                self._field_diagnostics.unavailable(
                    "Motion tracker pose", f"expected {count} poses, got {len(poses)}"
                )
                break
            error = _pose_error(poses[index])
            if error is not None:
                self._field_diagnostics.unavailable(
                    "Motion tracker pose", f"tracker {index}: {error}"
                )
                continue
            serial = str(serials[index] if index < len(serials) else index)
            trackers[serial] = {
                "pose": poses[index],
                "velocity": velocities[index],
                "acceleration": accelerations[index],
                "timestamp_ns": timestamp,
            }
        return trackers

    def _tracker_optional_rows(self, field: str, count: int) -> list[Any | None]:
        if not self.acquisition_plan.enabled("motion_trackers", field):
            return [None] * count
        getter_name = f"get_motion_tracker_{field}"
        values = self._requested_get(
            getter_name,
            f"Motion tracker {field}",
            _array_container_error,
        )
        if values is _MISSING:
            return [None] * count
        selected: list[Any | None] = []
        for index in range(count):
            if index >= len(values):
                self._field_diagnostics.unavailable(
                    f"Motion tracker {field}",
                    f"expected {count} rows, got {len(values)}",
                    action=f"continuing with {field}=None",
                )
                selected.append(None)
                continue
            error = _vector_error(values[index], 6)
            if error is not None:
                self._field_diagnostics.unavailable(
                    f"Motion tracker {field}",
                    f"tracker {index}: {error}",
                    action=f"continuing with {field}=None",
                )
                selected.append(None)
            else:
                selected.append(values[index])
        return selected
