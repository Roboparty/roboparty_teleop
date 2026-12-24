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
from roboparty_teleop.runtime import HealthState, TeleopPipeline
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
        self.recovered = threading.Event()
        self.resume = threading.Event()
        self.opened = False
        self.close_calls = 0

    def open(self) -> None:
        self.opened = True

    def publish(self, item: dict) -> None:
        assert self.opened
        self.items.append(item)
        if len(self.items) == 2:
            # Pause at publication: the cached frame would otherwise go stale
            # again in 10 ms if the test thread is descheduled.
            self.recovered.set()
            assert self.resume.wait(timeout=2.0)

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
    name = "fake"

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

    def visualization_snapshot(self, frame, reference, *, armed: bool) -> int:
        return reference.source_timestamp_ns


def runner_config(mode: str) -> TeleopConfig:
    return TeleopConfig(
        source_mode=mode,
        rate_hz=1000.0,
        freshness_timeout_ms=10.0,
        startup_timeout_ms=100.0,
        components=("body", "controllers"),
        processors=(),
        outputs=(),
        command_gate="always",
    )


class RecoveryRecordingPipeline(TeleopPipeline):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.recovery_inputs: list[tuple[int, bool, bool]] = []

    def handle_recovery_frame(
        self, raw_source_frame: SourceFrame, body_ready: bool
    ) -> bool:
        primary = bool(
            raw_source_frame.controllers.get("right", {}).get(
                "primary_button", False
            )
        )
        self.recovery_inputs.append(
            (raw_source_frame.timestamp_ns, bool(body_ready), primary)
        )
        return super().handle_recovery_frame(
            raw_source_frame, body_ready=body_ready
        )


def install_recording_pipeline(runner: UnifiedTeleopRunner):
    processor = RecordingProcessor()
    sink = RecordingSink()
    observer = RecordingObserver()
    runner.pipeline = RecoveryRecordingPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body", "controllers"}),
        [processor],
        {processor.name: [sink]},
        freshness_timeout_ms=runner.config.freshness_timeout_ms,
        observers=[observer],
    )
    runner._sinks = [sink]
    runner._observers = [observer]
    return processor, sink, observer


def run_in_thread(runner: UnifiedTeleopRunner):
    result: list[BaseException] = []

    def target() -> None:
        try:
            runner.run()
        except BaseException as exc:
            result.append(exc)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, result


def test_pipeline_latches_post_loss_a_rise_then_waits_for_fresh_body():
    class PelvisRetargeter:
        def retarget(self, poses):
            position, orientation = poses["Pelvis"]
            return [*position, *orientation, *([0.0] * 24)]

    class Observer:
        def __init__(self):
            self.status = None

        def set_status(self, status):
            self.status = status

    observer = Observer()
    processor = RP1GMRProcessor(
        PelvisRetargeter(), height_strategy="none", capture_visualization=False
    )
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body", "controllers"}),
        [processor],
        [],
        freshness_timeout_ms=5.0,
        observers=[observer],
    )

    first = pipeline.handle_source_frame(source_frame(1, pelvis_x=1.0))[0]
    moved = pipeline.handle_source_frame(source_frame(2, pelvis_x=2.0))[0]
    assert first.root_position[0] == pytest.approx(0.0)
    assert moved.root_position[0] == pytest.approx(1.0)

    pipeline.handle_tracking_lost()

    assert pipeline.watchdog.state is HealthState.STARTING
    assert pipeline._component_freshness == {}
    assert pipeline.recovery_pending is True

    # A held from before the loss is not a new edge and cannot authorize.
    assert not pipeline.handle_recovery_frame(
        source_frame(3, pelvis_x=50.0, primary=True), body_ready=False
    )
    # Once a release is observed, a new A press latches the recovery request
    # even while Body is still unavailable, matching rp1_deploy semantics.
    assert not pipeline.handle_recovery_frame(
        source_frame(4, pelvis_x=50.0, primary=False), body_ready=False
    )
    # Fresh Body alone must never resume application processing.
    assert not pipeline.handle_recovery_frame(
        source_frame(5, pelvis_x=50.0, primary=False), body_ready=True
    )
    # The A request may arrive while Body is unavailable again and is latched.
    assert not pipeline.handle_recovery_frame(
        source_frame(6, pelvis_x=50.0, primary=True), body_ready=False
    )

    assert processor._body_aligner._source_xy is None
    assert pipeline.watchdog.state is HealthState.STARTING
    # The first genuinely fresh Body frame completes the latched request; no
    # second A press is required after Body becomes available.
    assert pipeline.handle_recovery_frame(
        source_frame(7, pelvis_x=50.0, primary=True), body_ready=True
    )
    assert pipeline.recovery_pending is False

    recovered = pipeline.handle_source_frame(
        source_frame(7, pelvis_x=50.0, primary=True)
    )[0]
    assert recovered.root_position[0] == pytest.approx(1.0)
    assert pipeline.watchdog.state is HealthState.ACTIVE


def _assert_frozen(processor, sink, observer, expected_timestamp: int) -> None:
    assert processor.timestamps == [expected_timestamp]
    assert len(sink.items) == 1
    assert observer.snapshots == [expected_timestamp]


def _exercise_manual_recovery(source, processor, sink, observer, pipeline) -> None:
    initial_timestamp = processor.timestamps[0]

    # First observe release, then a fresh controller A edge while Body remains
    # the old cache. This latches a request but must not process old Body data.
    source.deliver(
        source_frame(
            8,
            body_timestamp_ns=70,
            imu_timestamp_ns=700,
            primary=False,
        )
    )
    wait_until(lambda: any(item[0] == 8 for item in pipeline.recovery_inputs))
    assert not any(
        body_ready for timestamp, body_ready, _ in pipeline.recovery_inputs
        if timestamp == 8
    )
    _assert_frozen(processor, sink, observer, initial_timestamp)

    source.deliver(
        source_frame(
            9,
            body_timestamp_ns=70,
            imu_timestamp_ns=700,
            primary=True,
        )
    )
    wait_until(lambda: (9, False, True) in pipeline.recovery_inputs)
    _assert_frozen(processor, sink, observer, initial_timestamp)

    # The next fresh Body frame completes the already-latched request.
    source.deliver(
        source_frame(
            10,
            pelvis_x=10.0,
            body_timestamp_ns=71,
            imu_timestamp_ns=701,
            primary=True,
        )
    )
    try:
        assert sink.recovered.wait(timeout=1.0)
        assert processor.timestamps == [initial_timestamp, 10]
        assert pipeline.recovery_pending is False
        assert len(sink.items) == 2
        assert observer.snapshots == [initial_timestamp, 10]
    finally:
        source.stop_requested = True
        sink.resume.set()


def test_polling_runner_requires_release_then_a_and_rejects_same_timestamp_cache(
    monkeypatch,
):
    class FakePollingSource:
        instance = None

        def __init__(self, *_args, **_kwargs):
            type(self).instance = self
            self.closed = False
            self.stop_requested = False
            self.current = source_frame(
                7, body_timestamp_ns=70, imu_timestamp_ns=700
            )

        def start(self):
            pass

        def poll(self):
            if self.stop_requested:
                raise PlannedStop("scenario complete")
            return self.current

        def deliver(self, frame):
            self.current = frame

        def close(self):
            self.closed = True

    monkeypatch.setattr("roboparty_teleop.runner.XRobotPollingSource", FakePollingSource)
    runner = UnifiedTeleopRunner(runner_config("polling"))
    processor, sink, observer = install_recording_pipeline(runner)
    thread, errors = run_in_thread(runner)

    wait_until(lambda: processor.timestamps == [7])
    wait_until(lambda: processor.tracking_lost_calls == 1)
    source = FakePollingSource.instance
    assert runner.pipeline.recovery_pending is True
    _assert_frozen(processor, sink, observer, 7)
    assert sink.opened and observer.started
    assert not source.closed

    _exercise_manual_recovery(
        source, processor, sink, observer, runner.pipeline
    )
    thread.join(1.0)
    assert not thread.is_alive()
    assert processor.tracking_lost_calls == 1
    assert len(errors) == 1 and isinstance(errors[0], PlannedStop)
    assert source.closed
    assert sink.close_calls == observer.close_calls == 1


def test_callback_runner_requires_release_then_a_and_freezes_without_confirmation(
    monkeypatch,
):
    class FakeCallbackSource:
        instance = None

        def __init__(self, callback, _sdk, **_kwargs):
            type(self).instance = self
            self.callback = callback
            self.closed = False
            self.stop_requested = False

        def start(self):
            pass

        def emit(self, frame):
            self.callback(frame)

        deliver = emit

        def raise_if_failed(self):
            if self.stop_requested:
                raise PlannedStop("scenario complete")

        def close(self):
            self.closed = True

    monkeypatch.setattr(
        "roboparty_teleop.runner.XRobotNativeCallbackSource", FakeCallbackSource
    )
    runner = UnifiedTeleopRunner(runner_config("callback"), sdk=object())
    processor, sink, observer = install_recording_pipeline(runner)
    thread, errors = run_in_thread(runner)
    wait_until(lambda: FakeCallbackSource.instance is not None or bool(errors))
    assert errors == []

    source = FakeCallbackSource.instance
    source.emit(source_frame(7, body_timestamp_ns=70, imu_timestamp_ns=700))
    wait_until(lambda: processor.timestamps == [7])
    wait_until(lambda: processor.tracking_lost_calls == 1)
    assert thread.is_alive()
    _assert_frozen(processor, sink, observer, 7)
    assert sink.opened and observer.started
    assert not source.closed

    _exercise_manual_recovery(
        source, processor, sink, observer, runner.pipeline
    )
    thread.join(1.0)
    assert not thread.is_alive()
    assert processor.tracking_lost_calls == 1
    assert len(errors) == 1 and isinstance(errors[0], PlannedStop)
    assert source.closed
    assert sink.close_calls == observer.close_calls == 1


def test_polling_callback_requires_release_then_a_and_rejects_old_cache(
    monkeypatch,
):
    class FakePollingSource:
        instance = None

        def __init__(self, *_args, **_kwargs):
            type(self).instance = self
            self.resume = threading.Event()
            self.closed = False
            self.stop_requested = False
            self.current = source_frame(
                7, body_timestamp_ns=70, imu_timestamp_ns=700
            )

        def start(self):
            pass

        def poll(self):
            if self.stop_requested:
                raise PlannedStop("scenario complete")
            return self.current

        def deliver(self, frame):
            self.current = frame

        def close(self):
            self.closed = True

    monkeypatch.setattr("roboparty_teleop.runner.XRobotPollingSource", FakePollingSource)
    runner = UnifiedTeleopRunner(runner_config("polling_callback"))
    processor, sink, observer = install_recording_pipeline(runner)
    thread, errors = run_in_thread(runner)

    wait_until(lambda: FakePollingSource.instance is not None)
    source = FakePollingSource.instance
    wait_until(lambda: processor.timestamps == [7])
    wait_until(lambda: processor.tracking_lost_calls == 1)
    assert thread.is_alive()
    _assert_frozen(processor, sink, observer, 7)
    assert sink.opened and observer.started and not source.closed

    _exercise_manual_recovery(
        source, processor, sink, observer, runner.pipeline
    )
    thread.join(1.0)

    assert not thread.is_alive()
    assert processor.tracking_lost_calls == 1
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)
    assert isinstance(errors[0].__cause__, PlannedStop)
    assert source.closed
    assert sink.close_calls == observer.close_calls == 1
