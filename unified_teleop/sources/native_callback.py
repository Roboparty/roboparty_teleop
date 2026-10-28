"""Native Python callback adapter for callback-capable XRobot Pybind builds."""

from collections.abc import Callable, Mapping
import sys
import time
from typing import Any

from ..acquisition import AcquisitionPlan
from .base import SourceFrame
from .body_fields import OptionalBodyFieldFilter, SourceFieldDiagnostics
from .xrobot import (
    _ALL_COMPONENTS,
    _MISSING,
    _array_container_error,
    _button_error,
    _pose_error,
    _pose_rows_error,
    _unit_scalar_error,
    _vector_error,
    _timestamp_rows_error,
)


class XRobotNativeCallbackSource:
    required_api = ("init", "register_frame_callback", "clear_frame_callback")

    def __init__(
        self,
        callback: Callable[[SourceFrame], None],
        sdk: Any | None = None,
        *,
        require_body: bool = True,
        emit_without_body: bool = False,
        read_body_pose: bool = True,
        read_body_velocity: bool = True,
        read_body_acceleration: bool = True,
        acquisition_plan: AcquisitionPlan | None = None,
    ) -> None:
        self.callback, self._sdk, self._started = callback, sdk, False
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
        self._error: BaseException | None = None

    @property
    def sdk(self) -> Any:
        if self._sdk is None:
            import xrobotoolkit_sdk as sdk
            self._sdk = sdk
        return self._sdk

    def start(self) -> None:
        missing = [name for name in self.required_api if not hasattr(self.sdk, name)]
        if missing:
            raise RuntimeError(f"xrobotoolkit_sdk lacks native callback API: {missing}")
        if not self._started:
            self.sdk.init()
            try:
                self.sdk.register_frame_callback(self._on_snapshot)
            except BaseException:
                close = getattr(self.sdk, "close", None)
                if close is not None:
                    close()
                raise
            self._started = True

    def _on_snapshot(self, snapshot: dict[str, Any]) -> None:
        try:
            self._handle_snapshot(snapshot)
        except BaseException as exc:
            if self._error is None:
                self._error = exc
                print(
                    f"[XRobot] native callback failed: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                    flush=True,
                )

    def _handle_snapshot(self, snapshot: Mapping[str, Any]) -> None:
        received_wall_time_ns = time.time_ns()
        # The current native extension builds a full snapshot. This adapter
        # still filters before touching an unselected component section.
        body = (
            self._snapshot_section(snapshot, "body", "Body")
            if self.read_body_pose
            else {}
        )
        reported_body_available = self._mapping_bool(
            body, "available", "Body availability", False
        )
        poses = None
        if reported_body_available:
            value = self._snapshot_value(
                body,
                "poses",
                "Body pose",
                lambda candidate: _pose_rows_error(candidate, 24),
            )
            if value is not _MISSING:
                poses = value
        body_available = reported_body_available and poses is not None
        if (
            self.require_body
            and not body_available
            and not self.emit_without_body
        ):
            return
        body_timestamp = self._mapping_timestamp(
            body, "timestamp_ns", "Body timestamp"
        )
        tracking_timestamp = self._mapping_timestamp(
            snapshot, "timestamp_ns", "Tracking timestamp", body_timestamp
        )
        imu_timestamps = (
            self._body_imu_timestamps(body) if body_available else None
        )
        body_component_timestamp = body_timestamp
        if not body_component_timestamp and imu_timestamps is not None:
            body_component_timestamp = max(
                (int(value) for value in imu_timestamps),
                default=0,
            )
        controllers = (
            self._controllers(snapshot)
            if "controllers" in self.acquisition_plan.components
            else {}
        )
        hands = (
            self._hands(snapshot)
            if "hands" in self.acquisition_plan.components
            else {}
        )
        headset_pose = None
        if self.acquisition_plan.enabled("head", "pose"):
            value = self._snapshot_value(
                snapshot, "headset_pose", "Head pose", _pose_error
            )
            if value is not _MISSING:
                headset_pose = value
        trackers = (
            self._motion_trackers(snapshot)
            if "motion_trackers" in self.acquisition_plan.components
            else {}
        )
        velocities = (
            self._body_fields.select("velocity", body.get("velocities"))
            if body_available and self._body_fields.enabled("velocity")
            else None
        )
        accelerations = (
            self._body_fields.select("acceleration", body.get("accelerations"))
            if body_available and self._body_fields.enabled("acceleration")
            else None
        )
        component_timestamps = {}
        for component in ("head", "controllers", "hands"):
            if component in self.acquisition_plan.components:
                component_timestamps[component] = tracking_timestamp
        if "body" in self.acquisition_plan.components or self._legacy_acquisition:
            component_timestamps["body"] = body_component_timestamp
        self.callback(
            SourceFrame(
                timestamp_ns=tracking_timestamp,
                body_timestamp_ns=body_timestamp,
                body=poses if body_available else None,
                controllers=controllers,
                hands=hands,
                headset_pose=headset_pose,
                velocities=velocities,
                accelerations=accelerations,
                imu_timestamps=imu_timestamps,
                motion_trackers=trackers,
                component_timestamps=component_timestamps,
                received_monotonic_ns=time.monotonic_ns(),
                received_wall_time_ns=received_wall_time_ns,
            )
        )

    def _mapping_bool(
        self,
        mapping: Mapping[str, Any],
        key: str,
        label: str,
        default: bool,
    ) -> bool:
        try:
            return bool(mapping.get(key, default))
        except Exception as exc:
            self._field_diagnostics.unavailable(
                label,
                f"snapshot access raised {type(exc).__name__}",
                action=f"using {default}",
            )
            return default

    def _mapping_timestamp(
        self,
        mapping: Mapping[str, Any],
        key: str,
        label: str,
        default: int = 0,
    ) -> int:
        try:
            timestamp = int(mapping.get(key, default) or default)
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            self._field_diagnostics.unavailable(
                label,
                f"expected a non-negative integer ({type(exc).__name__})",
                action=f"using timestamp_ns={default}",
            )
            return default
        if timestamp < 0:
            self._field_diagnostics.unavailable(
                label,
                "expected a non-negative integer",
                action=f"using timestamp_ns={default}",
            )
            return default
        return timestamp

    def _body_imu_timestamps(self, body: Mapping[str, Any]) -> Any:
        try:
            value = body.get("imu_timestamps")
        except Exception as exc:
            self._field_diagnostics.unavailable(
                "Body IMU timestamps",
                f"snapshot access raised {type(exc).__name__}",
                action="continuing without IMU timestamps",
            )
            return None
        error = _timestamp_rows_error(value, 24)
        if error is not None:
            self._field_diagnostics.unavailable(
                "Body IMU timestamps",
                error,
                action="continuing without IMU timestamps",
            )
            return None
        return value

    def _snapshot_section(
        self, snapshot: Mapping[str, Any], key: str, label: str
    ) -> Mapping[str, Any]:
        try:
            section = snapshot.get(key, {})
        except Exception as exc:
            self._field_diagnostics.unavailable(
                label, f"snapshot access raised {type(exc).__name__}"
            )
            return {}
        if not isinstance(section, Mapping):
            self._field_diagnostics.unavailable(label, "not a mapping")
            return {}
        return section

    def _snapshot_value(
        self,
        mapping: Mapping[str, Any],
        key: str,
        label: str,
        validator: Callable[[Any], str | None] | None = None,
    ) -> Any:
        try:
            if key not in mapping:
                self._field_diagnostics.unavailable(label, "not provided")
                return _MISSING
            value = mapping[key]
        except Exception as exc:
            self._field_diagnostics.unavailable(
                label, f"snapshot access raised {type(exc).__name__}"
            )
            return _MISSING
        error = (
            validator(value)
            if validator is not None and not self._legacy_acquisition
            else None
        )
        if error is not None:
            self._field_diagnostics.unavailable(label, error)
            return _MISSING
        return value

    def _controllers(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        section = self._snapshot_section(snapshot, "controllers", "Controllers")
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
        controllers = {}
        for side in ("left", "right"):
            raw_state = self._snapshot_section(section, side, f"Controller {side}")
            state = {}
            for field, validator in validators.items():
                if not self.acquisition_plan.enabled("controllers", field):
                    continue
                raw_name = raw_names.get(field, field)
                value = self._snapshot_value(
                    raw_state,
                    raw_name,
                    f"Controller {side}.{field}",
                    validator,
                )
                if value is not _MISSING:
                    state[raw_name] = value
            if state:
                controllers[side] = state
        return controllers

    def _hands(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        section = self._snapshot_section(snapshot, "hands", "Hands")
        hands = {}
        for side in ("left", "right"):
            raw_state = self._snapshot_section(section, side, f"Hand {side}")
            if not self.acquisition_plan.enabled("hands", "active"):
                continue
            active = self._snapshot_value(
                raw_state, "is_active", f"Hand {side}.active", _button_error
            )
            if active is _MISSING:
                continue
            state = {"is_active": active}
            if bool(active) and self.acquisition_plan.enabled("hands", "pose"):
                poses = self._snapshot_value(
                    raw_state,
                    "tracking_state",
                    f"Hand {side}.pose",
                    lambda value: _pose_rows_error(value, 26),
                )
                if poses is not _MISSING:
                    state["tracking_state"] = poses
            hands[side] = state
        return hands

    def _motion_trackers(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        motion = self._snapshot_section(
            snapshot, "motion_trackers", "Motion trackers"
        )
        count_raw = self._snapshot_value(
            motion, "count", "Motion tracker count"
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
        if count <= 0:
            if count < 0:
                self._field_diagnostics.unavailable(
                    "Motion tracker count", "expected a non-negative integer"
                )
            return {}
        poses = self._snapshot_value(
            motion,
            "poses",
            "Motion tracker pose",
            _array_container_error,
        )
        if poses is _MISSING:
            return {}
        velocities = self._tracker_optional_rows(motion, "velocity", count)
        accelerations = self._tracker_optional_rows(motion, "acceleration", count)
        try:
            raw_serials = motion.get("serial_numbers", ()) or ()
            serials = tuple(raw_serials)
            if isinstance(raw_serials, (str, bytes, Mapping)):
                raise TypeError("serial_numbers is not an array")
        except Exception as exc:
            self._field_diagnostics.unavailable(
                "Motion tracker serial numbers",
                f"snapshot access raised {type(exc).__name__}",
                action="using numeric tracker identifiers",
            )
            serials = ()
        timestamp = self._mapping_timestamp(
            motion, "timestamp_ns", "Motion tracker timestamp"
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

    def _tracker_optional_rows(
        self, motion: Mapping[str, Any], field: str, count: int
    ) -> list[Any | None]:
        if not self.acquisition_plan.enabled("motion_trackers", field):
            return [None] * count
        raw_name = {
            "velocity": "velocities",
            "acceleration": "accelerations",
        }[field]
        values = self._snapshot_value(
            motion,
            raw_name,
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

    def close(self) -> None:
        if self._started:
            try:
                self.sdk.clear_frame_callback()
            finally:
                try:
                    close = getattr(self.sdk, "close", None)
                    if close is not None:
                        close()
                finally:
                    self._started = False

    def raise_if_failed(self) -> None:
        if self._error is not None:
            raise RuntimeError("XRobot native callback failed") from self._error
