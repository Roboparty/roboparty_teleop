from __future__ import annotations

import threading
import time
import pytest

from roboparty_teleop.config import TeleopConfig
from roboparty_teleop.contract import BODY_JOINT_NAMES
from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.processors import RP1GMRProcessor
from roboparty_teleop.processors.base import RobotReference
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.runtime import TeleopPipeline
from roboparty_teleop.selector import FrameSelector
from roboparty_teleop.sources import SourceFrame


class PlannedStop(RuntimeError):
    """Terminate an otherwise persistent runner after the assertion scenario."""


def wait_until(predicate, *, timeout_s: float = 1.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.001)
    assert predicate(), "condition was not reached before timeout"


def source_frame(
    timestamp_ns: int,
    *,
    pelvis_x: float = 0.0,
    body_timestamp_ns: int | None = None,
    imu_timestamp_ns: int | None = None,
    primary: bool = False,
) -> SourceFrame:
    body_timestamp_ns = (
        timestamp_ns if body_timestamp_ns is None else body_timestamp_ns
    )
    imu_timestamp_ns = (
        body_timestamp_ns if imu_timestamp_ns is None else imu_timestamp_ns
    )
    poses = []
    for name in BODY_JOINT_NAMES:
        x = pelvis_x if name == "Pelvis" else 0.0
        poses.append([x, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0])
    return SourceFrame(
        timestamp_ns=timestamp_ns,
        body_timestamp_ns=body_timestamp_ns,
        body=poses,
        controllers={
            "right": {
                "pose": [0.2, 1.0, 0.3, 0.0, 0.0, 0.0, 1.0],
                "primary_button": primary,
            }
        },
        imu_timestamps=[imu_timestamp_ns] * len(BODY_JOINT_NAMES),
        component_timestamps={"body": body_timestamp_ns},
    )


class RecordingSink:
    def __init__(self) -> None:
        self.items: list[dict] = []
        self.opened = False
        self.close_calls = 0

    def open(self) -> None:
        self.opened = True

    def publish(self, item: dict) -> None:
        assert self.opened
        self.items.append(item)

    def close(self) -> None:
        self.close_calls += 1
        self.opened = False


class RecordingObserver:
    def __init__(self) -> None:
        self.started = False
        self.close_calls = 0
        self.statuses: list[str] = []
        self.snapshots: list[int] = []

    def start(self) -> None:
        self.started = True

    def set_status(self, status: str) -> None:
        self.statuses.append(status)

    def submit(self, snapshot: int) -> None:
        self.snapshots.append(snapshot)

    def raise_if_failed(self) -> None:
        pass

    def close(self) -> None:
        self.close_calls += 1
        self.started = False


class RecordingProcessor:
    name = "rp1_body"
    update_components = frozenset({"body"})

    def __init__(self) -> None:
        self.timestamps: list[int] = []
        self.tracking_lost_calls = 0

    def process(self, frame) -> RobotReference:
        self.timestamps.append(frame.source_timestamp_ns)
        return RobotReference(
            sequence_id=frame.sequence_id,
            source_timestamp_ns=frame.source_timestamp_ns,
            processor=self.name,
        )

    def on_tracking_lost(self) -> None:
        self.tracking_lost_calls += 1

    def visualization_snapshot(self, frame, reference) -> int:
        return reference.source_timestamp_ns


def runner_config(mode: str, *, outputs: bool) -> TeleopConfig:
    return TeleopConfig(
        source_mode=mode,
        rate_hz=1000.0,
        freshness_timeout_ms=30.0,
        startup_timeout_ms=1000.0,
        components=("body", "controllers"),
        processors=("rp1_body",) if outputs else (),
        processor_options={"rp1_body": {"retargeter": "none"}} if outputs else {},
        outputs=(
            {"type": "zmq", "processor": "rp1_body", "endpoint": "tcp://127.0.0.1:1"},
        ) if outputs else (),
        supervision={
            "output_rate_hz": 200.0, "delayed_after_ms": 10.0, "stale_after_ms": 30.0
        },
    )


class FakeSource:
    """Serve one current frame to the polling adapter or the native callback."""

    instance = None

    def __init__(self, *args, **_kwargs):
        type(self).instance = self
        self.callback = args[0] if args and callable(args[0]) else None
        self.current = source_frame(7, body_timestamp_ns=70, imu_timestamp_ns=700)
        self.closed = False
        self.stop_requested = False

    def start(self):
        if self.callback is not None:
            self.callback(self.current)

    def poll(self):
        if self.stop_requested:
            raise PlannedStop("scenario complete")
        return self.current

    def deliver(self, frame):
        self.current = frame
        if self.callback is not None:
            self.callback(frame)

    def raise_if_failed(self):
        if self.stop_requested:
            raise PlannedStop("scenario complete")

    def close(self):
        self.closed = True


def start_runner(monkeypatch, mode: str, *, outputs: bool):
    monkeypatch.setattr("roboparty_teleop.runner.XRobotPollingSource", FakeSource)
    monkeypatch.setattr("roboparty_teleop.runner.XRobotNativeCallbackSource", FakeSource)
    FakeSource.instance = None
    runner = UnifiedTeleopRunner(runner_config(mode, outputs=outputs), sdk=object())
    processor, sink, observer = RecordingProcessor(), RecordingSink(), RecordingObserver()
    runner.pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body", "controllers"}),
        [processor],
        freshness_timeout_ms=runner.config.freshness_timeout_ms,
        observers=[observer],
    )
    runner._observers = [observer]
    if outputs:
        runner._supervisor_worker.routes = {processor.name: [sink]}
    errors: list[BaseException] = []

    def target() -> None:
        try:
            runner.run()
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    wait_until(lambda: FakeSource.instance is not None or bool(errors))
    assert errors == []

    def finish() -> None:
        FakeSource.instance.stop_requested = True
        FakeSource.instance.deliver(source_frame(99, body_timestamp_ns=99))
        thread.join(1.0)
        assert not thread.is_alive()
        assert len(errors) == 1
        error = errors[0]
        assert isinstance(error, PlannedStop) or isinstance(error.__cause__, PlannedStop)
        assert FakeSource.instance.closed
        assert observer.close_calls == 1
        assert sink.close_calls == (1 if outputs else 0)

    return processor, sink, observer, finish


MODES = ["polling", "polling_callback", "callback"]


@pytest.mark.parametrize("mode", MODES)
def test_preview_resumes_by_itself_and_ignores_a_repeated_old_body(monkeypatch, mode):
    processor, _sink, observer, finish = start_runner(monkeypatch, mode, outputs=False)
    source = FakeSource.instance
    wait_until(lambda: processor.timestamps == [7])
    wait_until(lambda: processor.tracking_lost_calls == 1)
    assert "stale" in observer.statuses[-1]

    # The SDK repeats its cached Body while the pads still change.
    source.deliver(source_frame(8, body_timestamp_ns=70, imu_timestamp_ns=700, primary=True))
    time.sleep(0.02)
    assert processor.timestamps == [7]

    # Nothing goes to a robot, so new data continues without pressing A.
    source.deliver(source_frame(10, body_timestamp_ns=71, imu_timestamp_ns=701))
    wait_until(lambda: processor.timestamps == [7, 10])
    assert observer.snapshots == [7, 10]
    assert observer.statuses[-1] == "live"
    finish()


@pytest.mark.parametrize("mode", MODES)
def test_output_needs_a_at_start_and_again_after_a_loss(monkeypatch, mode):
    processor, sink, _observer, finish = start_runner(monkeypatch, mode, outputs=True)
    source = FakeSource.instance
    stamp = 100

    def walk(seconds: float, *, primary: bool = False) -> None:
        nonlocal stamp
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            stamp += 1
            source.deliver(source_frame(stamp, primary=primary))
            time.sleep(0.003)

    walk(0.05)
    assert processor.timestamps and sink.items == []
    walk(0.03, primary=True)
    walk(0.03)
    wait_until(lambda: bool(sink.items))

    time.sleep(0.08)
    sent = len(sink.items)
    # Data is back: nothing is sent until A is pressed again.
    walk(0.05)
    assert len(sink.items) == sent
    walk(0.03, primary=True)
    walk(0.03)
    assert len(sink.items) > sent
    finish()


@pytest.mark.parametrize("cause", ["stop", "loss"])
def test_walking_while_blocked_does_not_move_the_robot_on_release(cause):
    """The pelvis continues from the last sent position when A is pressed."""

    class PelvisRetargeter:
        def retarget(self, poses):
            position, orientation = poses["Pelvis"]
            return [*position, *orientation, *([0.0] * 24)]

    runner = UnifiedTeleopRunner(runner_config("callback", outputs=True), sdk=object())
    supervisor = runner._supervisor_worker.supervisor
    now = [1_000_000_000]
    supervisor._clock_ns = lambda: now[0]
    processor = RP1GMRProcessor(
        PelvisRetargeter(), name="rp1_body", height_strategy="none", capture_visualization=False
    )
    runner.pipeline = TeleopPipeline(
        XRobotFrameNormalizer(), FrameSelector({"body", "controllers"}), [processor]
    )
    stamp = 0

    def step(x: float, gap_ms: float = 10.0) -> None:
        nonlocal stamp
        stamp += 1
        now[0] += int(gap_ms * 1_000_000)
        frame = source_frame(stamp, pelvis_x=x)
        object.__setattr__(frame, "received_monotonic_ns", now[0])
        runner._process_frame(frame, changed_components=frozenset({"body"}))

    step(0.0)
    assert runner._request_start() is None
    step(0.2)
    step(0.4)
    sent = supervisor.decide().output.root_position[0]
    assert sent == pytest.approx(0.4)

    if cause == "stop":
        runner._request_stop()
        step(0.4)
    else:
        runner._on_input_stale()
        step(0.9, gap_ms=100.0)
    for index in range(20):
        step(0.9 + 0.05 * index)
    assert supervisor.decide().output is None

    assert runner._request_start() is None
    step(1.85)
    assert supervisor.decide().output.root_position[0] == pytest.approx(sent)
    step(1.90)
    assert supervisor.decide().output.root_position[0] == pytest.approx(sent + 0.05)
