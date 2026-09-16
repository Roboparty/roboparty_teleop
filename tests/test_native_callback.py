from unified_teleop.normalizer import XRobotFrameNormalizer
from unified_teleop.sources import XRobotNativeCallbackSource


class FakeCallbackSdk:
    def __init__(self): self.callback = None; self.closed = False
    def init(self): pass
    def register_frame_callback(self, callback): self.callback = callback
    def clear_frame_callback(self): self.callback = None
    def close(self): self.closed = True


def test_native_callback_converts_snapshot_and_cleans_up():
    sdk, frames = FakeCallbackSdk(), []
    source = XRobotNativeCallbackSource(
        frames.append,
        sdk,
        read_body_velocity=False,
        read_body_acceleration=False,
    )
    source.start()
    sdk.callback({"timestamp_ns": 10, "body": {"available": True, "timestamp_ns": 9, "poses": [[0]*7]}, "controllers": {"left": {}}})
    assert frames[0].timestamp_ns == 10 and frames[0].body == [[0]*7]
    assert frames[0].component_timestamps["body"] == 9
    source.close()
    assert sdk.callback is None and sdk.closed


def test_native_callback_filters_disabled_body_derivatives(capsys):
    sdk, frames = FakeCallbackSdk(), []
    source = XRobotNativeCallbackSource(
        frames.append,
        sdk,
        read_body_velocity=False,
        read_body_acceleration=False,
    )
    source.start()
    sdk.callback(
        {
            "timestamp_ns": 10,
            "body": {
                "available": True,
                "timestamp_ns": 9,
                "poses": [[0, 0, 0, 0, 0, 0, 1] for _ in range(24)],
                "velocities": [[float("nan")] * 6 for _ in range(24)],
                "accelerations": None,
                "imu_timestamps": [9] * 24,
            },
        }
    )

    assert frames[0].velocities is None
    assert frames[0].accelerations is None
    assert XRobotFrameNormalizer().normalize(frames[0]).body is not None
    assert "Body velocity data missing" not in capsys.readouterr().err
    source.close()


def test_native_callback_warns_once_for_requested_missing_derivatives(capsys):
    sdk, frames = FakeCallbackSdk(), []
    source = XRobotNativeCallbackSource(frames.append, sdk)
    source.start()
    snapshot = {
        "timestamp_ns": 10,
        "body": {
            "available": True,
            "timestamp_ns": 9,
            "poses": [[0, 0, 0, 0, 0, 0, 1] for _ in range(24)],
            "imu_timestamps": [9] * 24,
        },
    }
    sdk.callback(snapshot)
    sdk.callback(snapshot)

    assert len(frames) == 2
    assert frames[0].velocities is None
    assert frames[0].accelerations is None
    assert XRobotFrameNormalizer().normalize(frames[0]).body is not None
    stderr = capsys.readouterr().err
    assert stderr.count("Body velocity data missing or invalid") == 1
    assert stderr.count("Body acceleration data missing or invalid") == 1
    source.close()


def test_native_callback_does_not_parse_body_when_pose_is_disabled():
    sdk, frames = FakeCallbackSdk(), []
    source = XRobotNativeCallbackSource(
        frames.append,
        sdk,
        require_body=False,
        read_body_pose=False,
        read_body_velocity=False,
        read_body_acceleration=False,
    )
    source.start()
    sdk.callback({"timestamp_ns": 10, "body": object()})

    assert len(frames) == 1
    assert frames[0].body is None
    assert frames[0].body_timestamp_ns == 0
    assert frames[0].imu_timestamps is None
    assert frames[0].component_timestamps["body"] == 0
    source.close()


def test_native_callback_rejects_official_polling_only_sdk():
    class PollingOnly:
        def init(self): pass
    try:
        XRobotNativeCallbackSource(lambda frame: None, PollingOnly()).start()
    except RuntimeError as exc:
        assert "register_frame_callback" in str(exc)
    else:
        raise AssertionError("missing callback API was accepted")
