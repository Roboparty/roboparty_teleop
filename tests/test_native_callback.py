from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.sources import XRobotNativeCallbackSource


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


def test_ufo_snapshot_preserves_buttons_and_zero_clock_body(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from roboparty_teleop.config import load_config
    from roboparty_teleop.sinks.ros2 import Ros2UFOLatentSink

    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_HUMAN_HEIGHT", "1.75")
    monkeypatch.setenv("UFO_BACKWARD_ONNX", "/tmp/unused.onnx")
    config = load_config(Path(__file__).resolve().parents[1] / "configs/teleop_ufo.yaml")
    assert config.source_mode == "callback"
    sdk, frames, messages = FakeCallbackSdk(), [], []
    sink = Ros2UFOLatentSink('/z', control_topic='/buttons', model='m', robot_xml='r', checkpoint_id='05')
    sink._controls = SimpleNamespace(publish=messages.append)
    sink._control_type = lambda: SimpleNamespace(layout=SimpleNamespace(dim=[]))
    sink._dimension_type = SimpleNamespace

    def receive(frame):
        frames.append(frame)
        sink.on_source_sample(frame)

    source = XRobotNativeCallbackSource(receive, sdk, acquisition_plan=config.acquisition_plan)
    source.start()
    try:
        for generation, (a, b) in enumerate([(True, False), (False, True), (True, True)], 1):
            sdk.callback({
                'timestamp_ns': generation * 20_000_000,
                'controllers': {'right': {'primary_button': a, 'secondary_button': b},
                                'left': {'primary_button': False, 'secondary_button': False}},
                'body': {'available': True, 'timestamp_ns': 0,
                         'imu_timestamps': [generation * 20_000_000] * 24,
                         'poses': [[generation, 0, 0, 0, 0, 0, 1]] * 24},
            })
        source.raise_if_failed()
        assert [message.data[1] for message in messages] == [1, 2, 3]
        assert [(frame.body[0][0], frame.component_timestamps['body']) for frame in frames] == [
            (1, 20_000_000), (2, 40_000_000), (3, 60_000_000)]
    finally:
        source.close()
