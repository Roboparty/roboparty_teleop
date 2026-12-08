from __future__ import annotations

import threading
import time

import pytest

from roboparty_teleop.config import TeleopConfig
from roboparty_teleop.contract import TeleopValidationError
from roboparty_teleop.normalizer import XRobotFrameNormalizer
from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.runtime import TeleopPipeline
from roboparty_teleop.runtime.component_delta import SourceComponentTracker
from roboparty_teleop.selector import FrameSelector
from roboparty_teleop.sources import SourceFrame


def _pose(x: float = 0.0) -> list[float]:
    return [x, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _body(x: float = 0.0) -> list[list[float]]:
    return [_pose(x if index == 0 else 0.0) for index in range(24)]


def _hand(x: float = 0.0) -> dict[str, object]:
    return {
        "is_active": True,
        "tracking_state": [_pose(x if index == 0 else 0.0) for index in range(26)],
    }


def _inactive_hand(x: float = 0.0) -> dict[str, object]:
    return {
        "is_active": False,
        "tracking_state": [_pose(x) for _ in range(26)],
    }


def _controller(
    x: float = 0.0, *, primary: bool = False
) -> dict[str, object]:
    return {
        "pose": _pose(x),
        "trigger": 0.0,
        "grip": 0.0,
        "axis": (0.0, 0.0),
        "axis_click": False,
        "primary_button": primary,
        "secondary_button": False,
    }


def _frame(
    timestamp_ns: int,
    *,
    body_x: float = 0.0,
    body_timestamp_ns: int = 100,
    hand_x: float = 0.0,
    controller_x: float = 0.0,
    primary: bool = False,
) -> SourceFrame:
    return SourceFrame(
        timestamp_ns=timestamp_ns,
        body_timestamp_ns=body_timestamp_ns,
        body=_body(body_x),
        hands={"left": _hand(hand_x)},
        controllers={"right": _controller(controller_x, primary=primary)},
        imu_timestamps=[body_timestamp_ns] * 24,
        component_timestamps={
            "body": body_timestamp_ns,
            "hands": timestamp_ns,
            "controllers": timestamp_ns,
        },
        received_monotonic_ns=time.monotonic_ns(),
    )


def test_source_component_tracker_routes_independent_payload_changes():
    tracker = SourceComponentTracker(("body", "hands", "controllers"))

    initial = tracker.observe(_frame(1))
    assert "body" in initial
    assert {"hand:left", "hand:right", "hands"} <= initial
    assert {
        "controller:right:pose",
        "controller:right:joy",
        "controllers",
    } <= initial

    assert tracker.observe(_frame(2, hand_x=0.1)) == frozenset(
        {"hands", "hand:left"}
    )
    assert tracker.observe(_frame(3, hand_x=0.1, primary=True)) == frozenset(
        {"controllers", "controller:right:joy"}
    )
    assert tracker.observe(
        _frame(4, hand_x=0.1, primary=True, controller_x=0.2)
    ) == frozenset({"controllers", "controller:right:pose"})
    assert tracker.observe(
        _frame(5, body_x=0.3, hand_x=0.1, primary=True, controller_x=0.2)
    ) == frozenset({"body"})


def test_inactive_hand_cache_changes_do_not_repeat_inactive_event():
    tracker = SourceComponentTracker(("hands",))
    first = SourceFrame(timestamp_ns=1, hands={"left": _inactive_hand(0.0)})
    changed_cache = SourceFrame(
        timestamp_ns=2, hands={"left": _inactive_hand(0.5)}
    )
    active = SourceFrame(timestamp_ns=3, hands={"left": _hand(0.5)})

    assert "hand:left" in tracker.observe(first)
    assert tracker.observe(changed_cache) == frozenset()
    assert tracker.observe(active) == frozenset({"hands", "hand:left"})


def test_replayed_body_after_gap_is_not_new_primary_freshness():
    config = TeleopConfig(
        components=("body", "hands"),
        processors=(),
        outputs=(),
        retarget=False,
    )
    runner = UnifiedTeleopRunner(config, sdk=object())
    tracker = SourceComponentTracker(config.components)
    original = _frame(1)

    initial_changes = tracker.observe(original)
    fresh, accepted_key = runner._primary_freshness_changed(
        original, initial_changes, None
    )
    assert fresh is True

    missing = SourceFrame(
        timestamp_ns=2,
        body=None,
        hands={"left": _hand(0.1)},
        component_timestamps={"hands": 2},
        received_monotonic_ns=time.monotonic_ns(),
    )
    missing_changes = tracker.observe(missing)
    missing_routed, fresh, _ = runner._classify_component_changes(
        missing, missing_changes, accepted_key
    )
    assert fresh is False
    assert "body" in missing_routed

    replayed_changes = tracker.observe(original)
    assert "body" in replayed_changes
    replayed_routed, fresh, _ = runner._classify_component_changes(
        original, replayed_changes, accepted_key
    )
    assert fresh is False
    assert "body" not in replayed_routed

    older = _frame(3, body_x=0.2, body_timestamp_ns=99)
    older_changes = tracker.observe(older)
    older_routed, fresh, _ = runner._classify_component_changes(
        older, older_changes, accepted_key
    )
    assert fresh is False
    assert "body" not in older_routed


@pytest.mark.parametrize("imu_clock", [False, True])
def test_body_clock_restart_requires_gap_and_advancing_samples(imu_clock):
    from dataclasses import replace

    runner = UnifiedTeleopRunner(TeleopConfig(
        components=("body",), processors=(), outputs=(), retarget=False))
    tracker = SourceComponentTracker(("body",))
    accepted = None

    def receive(stamp, *, gap=False, available=True):
        nonlocal accepted
        frame = _frame(stamp, body_timestamp_ns=stamp)
        if imu_clock:
            frame = replace(frame, body_timestamp_ns=0)
        if not available:
            frame = replace(frame, body=None)
        routed, fresh, key = runner._classify_component_changes(
            frame, tracker.observe(frame), accepted, allow_clock_reset=gap)
        if fresh:
            accepted = key
            assert "body" in routed
        return fresh

    assert receive(100)
    assert not receive(40)  # A normal out-of-order packet cannot restart the clock.
    assert not receive(41)
    assert not receive(100, gap=True)  # Presence of the old cache is not new motion.
    assert not receive(40, gap=True)
    assert not receive(40, gap=True)
    assert not receive(39, gap=True)  # Still moving backward: keep waiting.
    assert not receive(0, gap=True, available=False)
    assert not receive(40, gap=True)  # Missing Body broke the candidate sequence.
    assert receive(41, gap=True)
    assert receive(42)
    assert not receive(40)  # Normal reorder filtering resumes on the new clock.


def test_equal_body_clock_with_changed_pose_remains_fresh():
    config = TeleopConfig(
        components=("body",),
        processors=(),
        outputs=(),
        retarget=False,
    )
    runner = UnifiedTeleopRunner(config, sdk=object())
    tracker = SourceComponentTracker(config.components)
    first = _frame(1, body_timestamp_ns=100)
    accepted_changes = tracker.observe(first)
    fresh, accepted_key = runner._primary_freshness_changed(
        first, accepted_changes, None
    )
    assert fresh is True

    changed_pose = _frame(2, body_x=0.2, body_timestamp_ns=100)
    changed = tracker.observe(changed_pose)
    routed, fresh, _ = runner._classify_component_changes(
        changed_pose, changed, accepted_key
    )

    assert fresh is True
    assert "body" in routed


def test_no_body_profile_uses_auxiliary_component_changes_as_freshness():
    config = TeleopConfig(
        components=("head", "controllers"),
        processors=(),
        outputs=(),
        retarget=False,
    )
    runner = UnifiedTeleopRunner(config, sdk=object())
    frame = SourceFrame(
        timestamp_ns=0,
        controllers={"right": _controller(0.1)},
        received_monotonic_ns=time.monotonic_ns(),
    )
    changes = SourceComponentTracker(config.components).observe(frame)

    routed, fresh, key = runner._classify_component_changes(
        frame, changes, None
    )

    assert fresh is True
    assert key == 0
    assert "controller:right:pose" in routed

    joy_only = SourceFrame(
        timestamp_ns=1,
        controllers={"right": _controller(0.1, primary=True)},
        received_monotonic_ns=time.monotonic_ns(),
    )
    joy_changes = SourceComponentTracker(config.components)
    joy_changes.observe(frame)
    changed = joy_changes.observe(joy_only)
    assert changed == frozenset({"controllers", "controller:right:joy"})
    _, fresh, _ = runner._classify_component_changes(joy_only, changed, key)
    assert fresh is False


@pytest.mark.parametrize(
    "components, options, message",
    [
        (
            ("head", "controllers"),
            {"wrist_source": "hand", "recenter_head_translation": False},
            "requires 'hands'",
        ),
        (
            ("controllers",),
            {"wrist_source": "controller", "recenter_head_translation": True},
            "requires 'head'",
        ),
    ],
)
def test_arm_processor_dependencies_are_validated_in_config(
    components, options, message
):
    with pytest.raises(TeleopValidationError, match=message):
        TeleopConfig(
            components=components,
            processors=("roboparty_arm_ik",),
            processor_options={"roboparty_arm_ik": options},
            outputs=(),
            retarget=False,
        )


class _RecordingProcessor:
    def __init__(
        self,
        name: str,
        required_components: frozenset[str],
        update_components: frozenset[str],
    ) -> None:
        self.name = name
        self.required_components = required_components
        self.update_components = update_components
        self.frames = []

    def process(self, frame):
        self.frames.append(frame)
        return RobotReference(
            sequence_id=frame.sequence_id,
            source_timestamp_ns=frame.source_timestamp_ns,
            processor=self.name,
        )


class _ComponentObserver:
    def __init__(self) -> None:
        self.updates: list[frozenset[str]] = []
        self.full_frames = 0

    def on_component_frame(self, _frame, changed_components) -> None:
        self.updates.append(frozenset(changed_components))

    def on_selected_frame(self, _frame) -> None:
        self.full_frames += 1


def test_pipeline_runs_only_processors_depending_on_changed_components():
    body = _RecordingProcessor("body", frozenset({"body"}), frozenset({"body"}))
    hand = _RecordingProcessor("hand", frozenset({"hands"}), frozenset({"hands"}))
    controller_pose = _RecordingProcessor(
        "controller_pose",
        frozenset({"controllers"}),
        frozenset({"controller:left:pose", "controller:right:pose"}),
    )
    observer = _ComponentObserver()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body", "hands", "controllers"}),
        [body, hand, controller_pose],
        [],
        observers=[observer],
    )

    pipeline.handle_source_frame(_frame(1), changed_components={"body"})
    pipeline.handle_source_frame(
        _frame(2, hand_x=0.1),
        changed_components={"hands", "hand:left"},
    )
    pipeline.handle_source_frame(
        _frame(3, hand_x=0.1, primary=True),
        changed_components={"controllers", "controller:right:joy"},
    )
    pipeline.handle_source_frame(
        _frame(4, hand_x=0.1, primary=True, controller_x=0.2),
        changed_components={"controllers", "controller:right:pose"},
    )

    assert len(body.frames) == 1
    assert len(hand.frames) == 1
    assert len(controller_pose.frames) == 1
    assert observer.updates == [
        frozenset({"body"}),
        frozenset({"hands", "hand:left"}),
        frozenset({"controllers", "controller:right:joy"}),
        frozenset({"controllers", "controller:right:pose"}),
    ]


def test_routed_body_pose_change_survives_a_frozen_sdk_timestamp():
    body = _RecordingProcessor("body", frozenset({"body"}), frozenset({"body"}))
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body"}),
        [body],
        [],
        freshness_timeout_ms=1.0,
    )

    pipeline.handle_source_frame(_frame(1), changed_components={"body"})
    time.sleep(0.003)
    pipeline.handle_source_frame(
        _frame(2, body_x=0.1), changed_components={"body"}
    )

    assert len(body.frames) == 2


def test_observer_stays_live_during_recovery_without_replaying_processors():
    body = _RecordingProcessor("body", frozenset({"body"}), frozenset({"body"}))
    hand = _RecordingProcessor(
        "hand", frozenset({"hands"}), frozenset({"hands"})
    )
    observer = _ComponentObserver()
    pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body", "hands", "controllers"}),
        [body, hand],
        [],
        observers=[observer],
    )

    pipeline.handle_tracking_lost()
    pipeline.handle_source_frame(
        _frame(1, hand_x=0.1),
        changed_components={"hands", "hand:left"},
    )
    assert observer.updates == [frozenset({"hands", "hand:left"})]
    assert body.frames == [] and hand.frames == []

    released = _frame(2, hand_x=0.1, primary=False)
    pressed = _frame(3, hand_x=0.1, primary=True)
    assert pipeline.handle_recovery_frame(released, body_ready=True) is False
    assert pipeline.handle_recovery_frame(pressed, body_ready=True) is True
    references = pipeline.handle_source_frame(
        pressed,
        changed_components={"controllers", "controller:right:joy"},
    )

    assert references == []
    assert body.frames == [] and hand.frames == []
    assert observer.updates[-1] == frozenset(
        {"controllers", "controller:right:joy"}
    )
    assert observer.full_frames == 0

    references = pipeline.handle_source_frame(
        _frame(4, body_x=0.1, hand_x=0.1, primary=True),
        changed_components={"body"},
    )
    assert [reference.processor for reference in references] == ["body"]
    assert len(body.frames) == 1 and hand.frames == []


def _wait_until(predicate, timeout_s: float = 1.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.001)
    assert predicate()


def test_supervised_runner_observes_aux_changes_without_rerunning_body(
    monkeypatch,
):
    class PlannedStop(RuntimeError):
        pass

    class FakeNativeSource:
        instance = None

        def __init__(self, callback, _sdk, **_kwargs):
            type(self).instance = self
            self.callback = callback
            self.stop_requested = False

        def start(self):
            pass

        def emit(self, frame):
            self.callback(frame)

        def raise_if_failed(self):
            if self.stop_requested:
                raise PlannedStop("done")

    class FakeWorker:
        def __init__(self) -> None:
            self.references = []
            self.buttons = []

        def observe(self, reference, **_kwargs):
            self.references.append(reference)

        def observe_buttons(self, **values):
            self.buttons.append(values)

        def mark_stale(self):
            pass

        def raise_if_failed(self):
            pass

    config = TeleopConfig(
        source_mode="callback",
        components=("body", "controllers", "hands"),
        processors=("rp1_gmr",),
        processor_options={
            "rp1_gmr": {
                "robot_xml": "/tmp/rp1.xml",
                "ik_config": "/tmp/gmr.json",
            }
        },
        outputs=(),
        command_gate="always",
        freshness_timeout_ms=500.0,
        startup_timeout_ms=500.0,
        supervision={
            "enabled": True,
            "output_rate_hz": 50.0,
            "delayed_after_ms": 200.0,
            "stale_after_ms": 400.0,
            "stale_action": "stop",
        },
    )
    runner = UnifiedTeleopRunner(config, sdk=object())
    body_processor = _RecordingProcessor(
        "rp1_gmr", frozenset({"body"}), frozenset({"body"})
    )
    observer = _ComponentObserver()
    runner.pipeline = TeleopPipeline(
        XRobotFrameNormalizer(),
        FrameSelector({"body", "controllers", "hands"}),
        [body_processor],
        {},
        observers=[observer],
    )
    runner._observers = [observer]
    worker = FakeWorker()
    runner._supervisor_worker = worker
    monkeypatch.setattr(
        "roboparty_teleop.runner.XRobotNativeCallbackSource", FakeNativeSource
    )

    errors = []

    def run():
        try:
            runner._run_supervised_callback(native=True)
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    _wait_until(lambda: FakeNativeSource.instance is not None)
    source = FakeNativeSource.instance

    source.emit(_frame(1))
    _wait_until(lambda: len(body_processor.frames) == 1)
    source.emit(_frame(2, hand_x=0.1))
    _wait_until(lambda: len(observer.updates) == 2)
    source.emit(_frame(3, hand_x=0.1, primary=True))
    _wait_until(lambda: len(observer.updates) == 3)

    source.emit(_frame(4, body_x=0.2, hand_x=0.1, primary=True))
    _wait_until(lambda: len(body_processor.frames) == 2)

    assert len(body_processor.frames) == 2
    assert len(worker.references) == 2
    assert observer.updates[1] == frozenset({"hands", "hand:left"})
    assert observer.updates[2] == frozenset(
        {"controllers", "controller:right:joy"}
    )
    assert observer.updates[3] == frozenset({"body"})

    source.stop_requested = True
    runner._buffer.put(_frame(5, body_x=0.2, hand_x=0.2, primary=True))
    thread.join(1.0)
    assert not thread.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], PlannedStop)
