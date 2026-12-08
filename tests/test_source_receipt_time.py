from dataclasses import replace

from roboparty_teleop.acquisition import AcquisitionPlan
from roboparty_teleop.sources import SourceFrame, XRobotNativeCallbackSource, XRobotPollingSource
from roboparty_teleop.sources.polling_callback import PollingCallbackAdapter


def test_polling_captures_wall_time_after_source_read(monkeypatch):
    now = [1_800_000_000_000_000_000]
    monkeypatch.setattr("roboparty_teleop.sources.xrobot.time.time_ns", lambda: now[0])

    class Sdk:
        def init(self):
            pass

        def get_time_stamp_ns(self):
            now[0] += 50_000_000
            return 123

        def get_headset_pose(self):
            return [0, 0, 0, 0, 0, 0, 1]

    source = XRobotPollingSource(
        Sdk(), require_body=False,
        acquisition_plan=AcquisitionPlan.from_input(("head",)),
    )
    source.start()
    frame = source.poll()
    assert frame.received_wall_time_ns == 1_800_000_000_050_000_000
    assert frame.timestamp_ns == 123


def test_native_captures_wall_time_before_snapshot_parsing(monkeypatch):
    now = [1_800_000_000_000_000_000]
    monkeypatch.setattr("roboparty_teleop.sources.native_callback.time.time_ns", lambda: now[0])

    class Snapshot(dict):
        def get(self, key, default=None):
            now[0] += 10_000_000
            return super().get(key, default)

    frames = []
    source = XRobotNativeCallbackSource(
        frames.append, require_body=False,
        acquisition_plan=AcquisitionPlan.from_input(("head",)),
    )
    source._handle_snapshot(Snapshot(timestamp_ns=123, headset_pose=[0, 0, 0, 0, 0, 0, 1]))
    assert len(frames) == 1
    assert frames[0].received_wall_time_ns == 1_800_000_000_000_000_000
    assert now[0] > frames[0].received_wall_time_ns


def test_receipt_clock_changes_do_not_emit_duplicate_sdk_cache():
    frame = SourceFrame(timestamp_ns=123, received_monotonic_ns=10, received_wall_time_ns=20)
    repeated = replace(frame, received_monotonic_ns=30, received_wall_time_ns=40)
    assert PollingCallbackAdapter._frame_identity(frame) == PollingCallbackAdapter._frame_identity(repeated)
    assert SourceFrame(timestamp_ns=123).received_wall_time_ns == 0
