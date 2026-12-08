from __future__ import annotations

import time

import pytest

from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.sources import PollingCallbackAdapter, XRobotPollingSource
from roboparty_teleop.sources.body_fields import OptionalBodyFieldFilter


class FakeSdk:
    def __init__(self, *, available: bool = True) -> None:
        self.available = available
        self.init_calls = 0
        self.close_calls = 0
        self.timestamp = 7
        self.a_button = False

    def init(self):
        self.init_calls += 1

    def close(self):
        self.close_calls += 1

    def is_body_data_available(self):
        return self.available

    def get_body_joints_pose(self):
        return [[1, 2, 3, 4, 5, 6, 7]]

    def get_body_joints_velocity(self):
        return [[0] * 6]

    def get_body_joints_acceleration(self):
        return [[0] * 6]

    def get_body_joints_timestamp(self):
        return [self.timestamp] * 24

    def get_body_timestamp_ns(self):
        return self.timestamp

    def get_left_controller_pose(self):
        return "left-pose"

    def get_right_controller_pose(self):
        return "right-pose"

    def get_left_hand_tracking_state(self):
        return []

    def get_right_hand_tracking_state(self):
        return []

    def get_A_button(self):
        return self.a_button


def test_xrobot_polling_source_injects_sdk_and_preserves_payload():
    sdk = FakeSdk()
    source = XRobotPollingSource(sdk)
    source.start()
    frame = source.poll()
    source.close()

    assert sdk.init_calls == 1
    assert sdk.close_calls == 1
    assert frame is not None
    assert frame.timestamp_ns == 7
    assert frame.body == [[1, 2, 3, 4, 5, 6, 7]]
    assert frame.controllers["left"]["pose"] == "left-pose"


def test_polling_source_returns_none_when_body_is_unavailable():
    source = XRobotPollingSource(FakeSdk(available=False))
    source.start()
    assert source.poll() is None
    source.close()


def test_polling_source_does_not_use_global_timestamp_for_body_freshness():
    sdk = FakeSdk()
    sdk.get_body_timestamp_ns = lambda: 0
    sdk.get_time_stamp_ns = lambda: 123456
    source = XRobotPollingSource(sdk)
    source.start()
    frame = source.poll()
    source.close()

    assert frame.timestamp_ns == 123456
    assert frame.body_timestamp_ns == 0
    assert frame.component_timestamps["body"] == 7


def test_polling_source_skips_disabled_body_derivative_getters():
    class PoseOnlySdk(FakeSdk):
        def __init__(self):
            super().__init__()
            self.velocity_calls = 0
            self.acceleration_calls = 0

        def get_body_joints_pose(self):
            return [[0, 0, 0, 0, 0, 0, 1] for _ in range(24)]

        def get_body_joints_velocity(self):
            self.velocity_calls += 1
            raise AssertionError("disabled velocity getter was called")

        def get_body_joints_acceleration(self):
            self.acceleration_calls += 1
            raise AssertionError("disabled acceleration getter was called")

    sdk = PoseOnlySdk()
    source = XRobotPollingSource(
        sdk,
        read_body_velocity=False,
        read_body_acceleration=False,
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.velocities is None
    assert frame.accelerations is None
    assert sdk.velocity_calls == 0
    assert sdk.acceleration_calls == 0
    normalized = XRobotFrameNormalizer().normalize(frame)
    assert normalized.body is not None
    assert normalized.body.velocities is None
    assert normalized.body.accelerations is None


def test_polling_source_warns_once_and_drops_unavailable_derivatives(capsys):
    class MissingDerivativesSdk(FakeSdk):
        def get_body_joints_pose(self):
            return [[0, 0, 0, 0, 0, 0, 1] for _ in range(24)]

        def get_body_joints_velocity(self):
            return None

        def get_body_joints_acceleration(self):
            return [[float("nan"), 0, 0, 0, 0, 0] for _ in range(24)]

    source = XRobotPollingSource(MissingDerivativesSdk())
    source.start()
    first = source.poll()
    second = source.poll()
    source.close()

    assert first is not None and second is not None
    assert first.velocities is None and first.accelerations is None
    normalized = XRobotFrameNormalizer().normalize(first)
    assert normalized.body is not None
    assert normalized.body.velocities is None
    assert normalized.body.accelerations is None
    stderr = capsys.readouterr().err
    assert stderr.count("Body velocity data missing or invalid") == 1
    assert stderr.count("Body acceleration data missing or invalid") == 1


def test_optional_body_field_warning_is_time_rate_limited(capsys):
    now = [100.0]
    field_filter = OptionalBodyFieldFilter(
        velocity=True,
        acceleration=False,
        warning_interval_s=5.0,
        clock=lambda: now[0],
    )
    invalid = [[float("nan"), 0, 0, 0, 0, 0] for _ in range(24)]
    valid = [[0, 0, 0, 0, 0, 0] for _ in range(24)]

    assert field_filter.select("velocity", invalid) is None
    assert field_filter.select("velocity", valid) is valid
    now[0] = 104.9
    assert field_filter.select("velocity", invalid) is None
    now[0] = 105.0
    assert field_filter.select("velocity", invalid) is None

    assert capsys.readouterr().err.count("Body velocity data missing or invalid") == 2


def test_polling_source_preserves_requested_valid_derivatives(capsys):
    class FullBodySdk(FakeSdk):
        def get_body_joints_pose(self):
            return [[0, 0, 0, 0, 0, 0, 1] for _ in range(24)]

        def get_body_joints_velocity(self):
            return [[1, 2, 3, 4, 5, 6] for _ in range(24)]

        def get_body_joints_acceleration(self):
            return [[6, 5, 4, 3, 2, 1] for _ in range(24)]

    source = XRobotPollingSource(FullBodySdk())
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    normalized = XRobotFrameNormalizer().normalize(frame)
    assert normalized.body is not None
    assert normalized.body.velocities[0] == (1.0, -3.0, 2.0, 4.0, -6.0, 5.0)
    assert normalized.body.accelerations[0] == (
        6.0,
        -4.0,
        5.0,
        3.0,
        -1.0,
        2.0,
    )
    assert capsys.readouterr().err == ""


def test_polling_source_does_not_read_body_when_pose_is_disabled():
    class NoBodySdk(FakeSdk):
        def is_body_data_available(self):
            raise AssertionError("disabled Body availability was queried")

        def get_body_timestamp_ns(self):
            raise AssertionError("disabled Body timestamp was queried")

    source = XRobotPollingSource(
        NoBodySdk(),
        require_body=False,
        read_body_pose=False,
        read_body_velocity=False,
        read_body_acceleration=False,
    )
    source.start()
    frame = source.poll()
    source.close()

    assert frame is not None
    assert frame.body is None


def test_body_derivatives_cannot_be_read_without_body_pose():
    with pytest.raises(ValueError, match="require read_body_pose"):
        XRobotPollingSource(
            FakeSdk(),
            require_body=False,
            read_body_pose=False,
            read_body_velocity=True,
            read_body_acceleration=False,
        )


def test_polling_callback_adapter_deduplicates_timestamps():
    sdk = FakeSdk()
    source = XRobotPollingSource(sdk)
    received = []
    adapter = PollingCallbackAdapter(source, received.append, period_s=0.001)
    adapter.start()
    deadline = time.monotonic() + 1.0
    while not received and time.monotonic() < deadline:
        time.sleep(0.002)
    assert len(received) == 1
    sdk.timestamp = 8
    deadline = time.monotonic() + 1.0
    while len(received) < 2 and time.monotonic() < deadline:
        time.sleep(0.002)
    adapter.stop()
    assert [frame.timestamp_ns for frame in received] == [7, 8]


def test_polling_callback_delivers_controller_change_with_same_timestamp():
    sdk = FakeSdk()
    sdk.get_time_stamp_ns = lambda: 100
    source = XRobotPollingSource(sdk)
    received = []
    adapter = PollingCallbackAdapter(source, received.append, period_s=0.001)
    adapter.start()
    deadline = time.monotonic() + 1.0
    while not received and time.monotonic() < deadline:
        time.sleep(0.002)

    sdk.a_button = True
    deadline = time.monotonic() + 1.0
    while len(received) < 2 and time.monotonic() < deadline:
        time.sleep(0.002)
    adapter.stop()

    assert len(received) == 2
    assert [frame.timestamp_ns for frame in received] == [100, 100]
    assert received[1].controllers["right"]["primary_button"] is True


def test_polling_callback_reports_unchanged_button_level_on_every_sample():
    sdk = FakeSdk()
    source = XRobotPollingSource(sdk)
    received = []
    sampled = []
    adapter = PollingCallbackAdapter(
        source,
        received.append,
        period_s=0.001,
        sample_callback=lambda frame: sampled.append(
            frame.controllers["right"]["primary_button"]
        ),
    )
    adapter.start()
    deadline = time.monotonic() + 1.0
    while len(sampled) < 3 and time.monotonic() < deadline:
        time.sleep(0.002)
    adapter.stop()

    assert sampled[:3] == [False, False, False]
    assert len(received) == 1


def test_period_must_be_positive():
    with pytest.raises(ValueError):
        PollingCallbackAdapter(XRobotPollingSource(FakeSdk()), lambda _frame: None, period_s=0)
