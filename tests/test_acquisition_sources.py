from __future__ import annotations

from collections import Counter

import pytest

from roboparty_teleop.acquisition import AcquisitionPlan
from roboparty_teleop.sources import XRobotNativeCallbackSource, XRobotPollingSource


def _pose(x: float = 0.0) -> list[float]:
    return [x, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _plan(component: str, **enabled: bool) -> AcquisitionPlan:
    fields = {
        "body": ("pose", "velocity", "acceleration"),
        "controllers": (
            "pose",
            "trigger",
            "grip",
            "axis",
            "axis_click",
            "primary",
            "secondary",
        ),
        "hands": ("pose", "active"),
        "head": ("pose",),
        "motion_trackers": ("pose", "velocity", "acceleration"),
    }[component]
    return AcquisitionPlan.from_input(
        (component,),
        {component: {field: bool(enabled.get(field, False)) for field in fields}},
    )


class _LifecycleSdk:
    def init(self) -> None:
        pass

    def close(self) -> None:
        pass

    def get_time_stamp_ns(self) -> int:
        return 100


def test_polling_calls_only_selected_controller_getters() -> None:
    class Sdk(_LifecycleSdk):
        def __init__(self) -> None:
            self.calls: Counter[str] = Counter()

        def get_time_stamp_ns(self) -> int:
            self.calls["timestamp"] += 1
            return 100

        def get_X_button(self) -> bool:
            self.calls["left_primary"] += 1
            return False

        def get_A_button(self) -> bool:
            self.calls["right_primary"] += 1
            return True

        def __getattr__(self, name: str):
            if name.startswith(("get_", "is_", "num_")):
                def unexpected():
                    self.calls[name] += 1
                    raise AssertionError(f"unselected getter called: {name}")

                return unexpected
            raise AttributeError(name)

    sdk = Sdk()
    source = XRobotPollingSource(
        sdk,
        require_body=False,
        acquisition_plan=_plan("controllers", primary=True),
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.controllers == {
        "left": {"primary_button": False},
        "right": {"primary_button": True},
    }
    assert sdk.calls == Counter(
        {"timestamp": 1, "left_primary": 1, "right_primary": 1}
    )


def test_polling_reads_hand_pose_only_after_active() -> None:
    class Sdk(_LifecycleSdk):
        def __init__(self) -> None:
            self.events: list[str] = []

        def get_left_hand_is_active(self) -> int:
            self.events.append("left_active")
            return 0

        def get_left_hand_tracking_state(self):
            raise AssertionError("inactive left hand pose getter was called")

        def get_right_hand_is_active(self) -> int:
            self.events.append("right_active")
            return 1

        def get_right_hand_tracking_state(self):
            self.events.append("right_pose")
            return [_pose(float(index)) for index in range(26)]

    sdk = Sdk()
    source = XRobotPollingSource(
        sdk,
        require_body=False,
        acquisition_plan=_plan("hands", pose=True, active=True),
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.hands["left"] == {"is_active": 0}
    assert len(frame.hands["right"]["tracking_state"]) == 26
    assert sdk.events == ["left_active", "right_active", "right_pose"]


def test_polling_tracker_short_or_missing_derivatives_degrade_to_none(
    capsys,
) -> None:
    class Sdk(_LifecycleSdk):
        def num_motion_data_available(self) -> int:
            return 2

        def get_motion_tracker_pose(self):
            return [_pose(1.0), _pose(2.0)]

        def get_motion_tracker_velocity(self):
            return [[1.0] * 6]

        def get_motion_tracker_serial_numbers(self):
            return ["one", "two"]

        def get_motion_timestamp_ns(self) -> int:
            return 90

    source = XRobotPollingSource(
        Sdk(),
        require_body=False,
        acquisition_plan=_plan(
            "motion_trackers", pose=True, velocity=True, acceleration=True
        ),
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.motion_trackers["one"]["velocity"] == [1.0] * 6
    assert frame.motion_trackers["two"]["velocity"] is None
    assert frame.motion_trackers["one"]["acceleration"] is None
    assert frame.motion_trackers["two"]["acceleration"] is None
    stderr = capsys.readouterr().err
    assert "Motion tracker velocity data missing or invalid" in stderr
    assert "Motion tracker acceleration data missing or invalid" in stderr


def test_polling_body_metadata_failure_uses_pose_fallback(capsys) -> None:
    class Sdk(_LifecycleSdk):
        def is_body_data_available(self) -> bool:
            return True

        def get_body_joints_pose(self):
            return [_pose(float(index)) for index in range(24)]

    source = XRobotPollingSource(
        Sdk(),
        acquisition_plan=_plan(
            "body", pose=True, velocity=False, acceleration=False
        ),
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.body is not None
    assert frame.body_timestamp_ns == 0
    assert frame.imu_timestamps is None
    stderr = capsys.readouterr().err
    assert "Body timestamp data missing or invalid" in stderr
    assert "Body IMU timestamps data missing or invalid" in stderr


def test_polling_body_availability_failure_is_a_tracking_gap(capsys) -> None:
    class Sdk(_LifecycleSdk):
        def is_body_data_available(self) -> bool:
            raise RuntimeError("temporary SDK failure")

    source = XRobotPollingSource(
        Sdk(),
        emit_without_body=True,
        acquisition_plan=_plan(
            "body", pose=True, velocity=False, acceleration=False
        ),
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.body is None
    assert "Body availability data missing or invalid" in capsys.readouterr().err


def test_requested_controller_failures_warn_and_omit_raw_keys(capsys) -> None:
    class Sdk(_LifecycleSdk):
        def get_left_trigger(self):
            raise RuntimeError("controller offline")

        def get_right_trigger(self):
            return 2.0

    source = XRobotPollingSource(
        Sdk(),
        require_body=False,
        acquisition_plan=_plan("controllers", trigger=True),
    )
    source.start()
    first = source.poll()
    second = source.poll()
    source.close()

    assert first is not None and second is not None
    assert first.controllers == second.controllers == {}
    stderr = capsys.readouterr().err
    assert stderr.count("Controller left.trigger data missing or invalid") == 1
    assert stderr.count("Controller right.trigger data missing or invalid") == 1


def test_polling_bad_global_timestamp_falls_back_to_zero(capsys) -> None:
    class Sdk(_LifecycleSdk):
        def get_time_stamp_ns(self):
            return "bad"

        def get_X_button(self) -> bool:
            return False

        def get_A_button(self) -> bool:
            return True

    source = XRobotPollingSource(
        Sdk(),
        require_body=False,
        acquisition_plan=_plan("controllers", primary=True),
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.timestamp_ns == 0
    assert "Tracking timestamp data missing or invalid" in capsys.readouterr().err


def test_polling_negative_tracker_timestamp_falls_back_to_zero(capsys) -> None:
    class Sdk(_LifecycleSdk):
        def num_motion_data_available(self) -> int:
            return 1

        def get_motion_tracker_pose(self):
            return [_pose(1.0)]

        def get_motion_tracker_serial_numbers(self):
            return ["tracker"]

        def get_motion_timestamp_ns(self) -> int:
            return -1

    source = XRobotPollingSource(
        Sdk(),
        require_body=False,
        acquisition_plan=_plan("motion_trackers", pose=True),
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.motion_trackers["tracker"]["timestamp_ns"] == 0
    assert "Motion tracker timestamp data missing or invalid" in capsys.readouterr().err


class _CallbackSdk:
    def __init__(self) -> None:
        self.callback = None

    def init(self) -> None:
        pass

    def register_frame_callback(self, callback) -> None:
        self.callback = callback

    def clear_frame_callback(self) -> None:
        self.callback = None

    def close(self) -> None:
        pass


class _ObservedMapping(dict):
    def __init__(self, *args, accesses: list[str], prefix: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.accesses = accesses
        self.prefix = prefix

    def get(self, key, default=None):
        self.accesses.append(f"{self.prefix}{key}")
        return super().get(key, default)

    def __getitem__(self, key):
        self.accesses.append(f"{self.prefix}{key}")
        return super().__getitem__(key)


def test_native_callback_never_accesses_unselected_sections_or_fields() -> None:
    accesses: list[str] = []
    left = _ObservedMapping(
        {"primary_button": False, "pose": object()},
        accesses=accesses,
        prefix="controllers.left.",
    )
    right = _ObservedMapping(
        {"primary_button": True, "pose": object()},
        accesses=accesses,
        prefix="controllers.right.",
    )
    controllers = _ObservedMapping(
        {"left": left, "right": right}, accesses=accesses, prefix="controllers."
    )
    snapshot = _ObservedMapping(
        {
            "timestamp_ns": 100,
            "controllers": controllers,
            "body": object(),
            "hands": object(),
            "headset_pose": object(),
            "motion_trackers": object(),
        },
        accesses=accesses,
    )
    sdk, frames = _CallbackSdk(), []
    source = XRobotNativeCallbackSource(
        frames.append,
        sdk,
        require_body=False,
        acquisition_plan=_plan("controllers", primary=True),
    )
    source.start()
    sdk.callback(snapshot)
    source.close()

    assert frames[0].controllers["right"] == {"primary_button": True}
    assert "body" not in accesses
    assert "hands" not in accesses
    assert "headset_pose" not in accesses
    assert "motion_trackers" not in accesses
    assert "controllers.left.pose" not in accesses
    assert "controllers.right.pose" not in accesses


def test_native_body_does_not_access_disabled_derivatives() -> None:
    accesses: list[str] = []
    body = _ObservedMapping(
        {
            "available": True,
            "poses": [_pose(float(index)) for index in range(24)],
            "timestamp_ns": 90,
            "imu_timestamps": [90] * 24,
            "velocities": object(),
            "accelerations": object(),
        },
        accesses=accesses,
        prefix="body.",
    )
    sdk, frames = _CallbackSdk(), []
    source = XRobotNativeCallbackSource(
        frames.append,
        sdk,
        acquisition_plan=_plan(
            "body", pose=True, velocity=False, acceleration=False
        ),
    )
    source.start()
    sdk.callback({"timestamp_ns": 100, "body": body})
    source.close()

    assert frames[0].body is not None
    assert "body.velocities" not in accesses
    assert "body.accelerations" not in accesses


def test_native_tracker_short_or_missing_derivatives_degrade_to_none(
    capsys,
) -> None:
    sdk, frames = _CallbackSdk(), []
    source = XRobotNativeCallbackSource(
        frames.append,
        sdk,
        require_body=False,
        acquisition_plan=_plan(
            "motion_trackers", pose=True, velocity=True, acceleration=True
        ),
    )
    source.start()
    sdk.callback(
        {
            "timestamp_ns": 100,
            "motion_trackers": {
                "count": 2,
                "poses": [_pose(1.0), _pose(2.0)],
                "velocities": [[1.0] * 6],
                "serial_numbers": ["one", "two"],
                "timestamp_ns": 90,
            },
        }
    )
    source.close()

    assert frames[0].motion_trackers["one"]["velocity"] == [1.0] * 6
    assert frames[0].motion_trackers["two"]["velocity"] is None
    assert frames[0].motion_trackers["one"]["acceleration"] is None
    assert frames[0].motion_trackers["two"]["acceleration"] is None
    stderr = capsys.readouterr().err
    assert "Motion tracker velocity data missing or invalid" in stderr
    assert "Motion tracker acceleration data missing or invalid" in stderr


def test_native_malformed_metadata_falls_back_without_dropping_pose(capsys) -> None:
    plan = AcquisitionPlan.from_input(
        ("body", "motion_trackers"),
        {
            "body": {
                "pose": True,
                "velocity": False,
                "acceleration": False,
            },
            "motion_trackers": {
                "pose": True,
                "velocity": False,
                "acceleration": False,
            },
        },
    )
    sdk, frames = _CallbackSdk(), []
    source = XRobotNativeCallbackSource(
        frames.append,
        sdk,
        acquisition_plan=plan,
    )
    source.start()
    sdk.callback(
        {
            "timestamp_ns": 100,
            "body": {
                "available": True,
                "poses": [_pose(float(index)) for index in range(24)],
                "timestamp_ns": 0,
                "imu_timestamps": 7,
            },
            "motion_trackers": {
                "count": 1,
                "poses": [_pose(1.0)],
                "serial_numbers": 7,
                "timestamp_ns": "bad",
            },
        }
    )
    source.raise_if_failed()
    source.close()

    assert len(frames) == 1
    assert frames[0].body is not None
    assert frames[0].imu_timestamps is None
    assert set(frames[0].motion_trackers) == {"0"}
    assert frames[0].motion_trackers["0"]["timestamp_ns"] == 0
    stderr = capsys.readouterr().err
    assert "Body IMU timestamps data missing or invalid" in stderr
    assert "Motion tracker serial numbers data missing or invalid" in stderr
    assert "Motion tracker timestamp data missing or invalid" in stderr


def test_native_callback_error_is_reported_to_runner(capsys) -> None:
    sdk = _CallbackSdk()

    def fail(_frame) -> None:
        raise ValueError("consumer rejected frame")

    source = XRobotNativeCallbackSource(
        fail,
        sdk,
        require_body=False,
        acquisition_plan=_plan("controllers", primary=True),
    )
    source.start()
    sdk.callback(
        {
            "timestamp_ns": 100,
            "controllers": {
                "left": {"primary_button": False},
                "right": {"primary_button": True},
            },
        }
    )

    with pytest.raises(RuntimeError, match="native callback failed") as exc_info:
        source.raise_if_failed()
    assert isinstance(exc_info.value.__cause__, ValueError)
    assert "native callback failed: ValueError" in capsys.readouterr().err
    source.close()
