from __future__ import annotations

import threading
import time

import pytest

from roboparty_teleop.config import TeleopConfig
from roboparty_teleop.deploy import DeployReferencePolicy
from roboparty_teleop.deploy.hands import HandOutputPolicy
from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.runtime import (
    ReferenceState,
    ReferenceSupervisor,
    SupervisedOutputWorker,
    TeleopPipeline,
)
from roboparty_teleop.sources import SourceFrame


def _reference(sequence: int) -> RobotReference:
    return RobotReference(
        sequence_id=sequence,
        source_timestamp_ns=sequence * 10,
        processor="rp1_gmr",
        joint_position=[float(sequence)],
    )


def _wait_until(predicate, timeout_s: float = 1.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.002)
    assert predicate()


def test_supervisor_worker_owns_output_and_stops_stale_publication():
    class Sink:
        def __init__(self) -> None:
            self.payloads: list[dict[str, int]] = []
            self.published = threading.Event()
            self.opened = False
            self.lifecycle_threads: list[tuple[str, int]] = []

        def open(self):
            self.opened = True
            self.lifecycle_threads.append(("open", threading.get_ident()))

        def publish(self, payload):
            assert self.opened
            self.lifecycle_threads.append(("publish", threading.get_ident()))
            self.payloads.append(payload)
            self.published.set()

        def close(self):
            self.opened = False
            self.lifecycle_threads.append(("close", threading.get_ident()))

    class Observer:
        def __init__(self) -> None:
            self.statuses: list[str] = []

        def set_supervisor_status(self, status, *, color):
            self.statuses.append(status)

    sink = Sink()
    observer = Observer()
    supervisor = ReferenceSupervisor(
        start_locked=False,
        delayed_after_ms=20,
        stale_after_ms=50,
        stale_action="stop",
    )
    worker = SupervisedOutputWorker(
        supervisor,
        {"rp1_gmr": [sink]},
        lambda reference: {"sequence": reference.sequence_id},
        output_rate_hz=200,
        observers=[observer],
    )
    worker.start()
    try:
        worker.observe(_reference(1))
        assert sink.published.wait(1.0)
        _wait_until(lambda: supervisor.state is ReferenceState.STALE)
        time.sleep(0.02)
        stale_count = len(sink.payloads)
        time.sleep(0.03)
        assert len(sink.payloads) == stale_count

        # A new reference alone does not resume output; A does.
        worker.observe(_reference(2))
        assert not worker.observe_buttons(
            right_primary=False, right_secondary=False
        )
        assert worker.observe_buttons(
            right_primary=True, right_secondary=False
        )
        _wait_until(lambda: len(sink.payloads) > stale_count)
        assert sink.payloads[-1] == {"sequence": 2}
        assert any("STALE" in status for status in observer.statuses)
        assert any("LIVE" in status for status in observer.statuses)
    finally:
        worker.stop()
    assert not sink.opened
    assert {thread_id for _, thread_id in sink.lifecycle_threads} == {
        sink.lifecycle_threads[0][1]
    }


def _supervised_config() -> TeleopConfig:
    return TeleopConfig(
        components=("body", "controllers"),
        processors=("rp1_gmr",),
        processor_options={
            "rp1_gmr": {
                "robot_xml": "/tmp/rp1.xml",
                "ik_config": "/tmp/xrobot_to_rp1.json",
            }
        },
        outputs=(
            {
                "type": "zmq",
                "processor": "rp1_gmr",
                "endpoint": "tcp://127.0.0.1:28799",
            },
        ),
        supervision={
            "enabled": True,
            "output_rate_hz": 50,
            "delayed_after_ms": 100,
            "stale_after_ms": 200,
            "stale_action": "stop",
        },
    )


def test_only_the_output_worker_owns_sinks():
    runner = UnifiedTeleopRunner(_supervised_config())
    assert not hasattr(runner.pipeline, "sinks")
    assert runner._supervisor_worker is not None
    assert len(runner._supervisor_worker.routes["rp1_gmr"]) == 1


@pytest.mark.parametrize("mode", ["polling", "polling_callback"])
def test_ufo_rejects_split_getter_sampling(mode):
    from dataclasses import replace

    output = dict(type="ros2_ufo_latent", processor="rp1_gmr", topic="/z",
                  control_topic="/buttons", model="m", robot_xml="r", checkpoint_id="05")
    with pytest.raises(ValueError, match="input.mode: callback"):
        UnifiedTeleopRunner(replace(_supervised_config(), source_mode=mode, outputs=(output,)))


@pytest.mark.parametrize("output_type, ufo", [
    ("zmq", False), ("sim2real_zmq", False), ("ros2_ufo_latent", True),
])
def test_source_age_metadata_is_opt_in(output_type, ufo, monkeypatch):
    from dataclasses import replace
    import time

    output = {**_supervised_config().outputs[0], "type": output_type}
    if ufo:
        output.pop("endpoint")
        output.update(topic="/z", control_topic="/buttons", model="m", robot_xml="r", checkpoint_id="05")
    runner = UnifiedTeleopRunner(replace(_supervised_config(), outputs=(output,),
                                        source_mode="callback" if ufo else "polling"))
    assert runner._keyboard.reference_only == ufo
    reference = replace(_reference(1), body_position=[[0, 0, 0.8]],
        body_orientation=[[1, 0, 0, 0]], metadata={"joint_names": ["joint_a"],
            "body_names": ["base_link"], "publish_t_ns": 175, "custom": "keep"})
    original = runner.pipeline.encoder(reference)
    monkeypatch.setattr(runner.pipeline, "handle_source_frame", lambda *args, **kwargs: [reference])
    monkeypatch.setattr(runner._supervisor_worker.supervisor, "_clock_ns", lambda: 1_075_000_000)
    monkeypatch.setattr(time, "monotonic_ns", lambda: 1_075_000_000)
    runner._process_frame(
        SourceFrame(timestamp_ns=10, received_monotonic_ns=1_000_000_000),
        changed_components=frozenset({"body"}))
    observed = runner._supervisor_worker.supervisor.latest_reference()
    payload = runner.pipeline.encoder(observed)
    if ufo:
        assert payload["metadata"]["input_observed_monotonic_ns"] == 1_000_000_000
    else:
        assert payload == original
        assert runner._sinks[0]._encoder(payload) == runner._sinks[0]._encoder(original)
    assert runner.pipeline.encoder(reference) == original


def test_callback_ingress_latches_button_edges_before_latest_frame_conflation():
    runner = UnifiedTeleopRunner(_supervised_config())

    class ButtonRecorder:
        def __init__(self) -> None:
            self.values: list[tuple[bool, bool]] = []

        def observe_buttons(
            self, *, right_primary, right_secondary, left_primary
        ):
            self.values.append((left_primary, right_primary, right_secondary))

    recorder = ButtonRecorder()
    runner._supervisor_worker = recorder
    released = SourceFrame(
        timestamp_ns=1,
        controllers={"right": {"primary_button": False}},
    )
    pressed = SourceFrame(
        timestamp_ns=2,
        controllers={"right": {"primary_button": True}},
    )
    left_stop = SourceFrame(
        timestamp_ns=3,
        controllers={"left": {"primary_button": True}},
    )
    runner._buffer_native_frame(released)
    runner._buffer_native_frame(pressed)
    runner._buffer_native_frame(left_stop)

    # The Body/latest-frame path may intentionally retain only the press, but
    # the Supervisor has already received both levels and can detect the edge.
    buffered, generation = runner._buffer.wait_next(0, 0)
    assert generation == 3
    assert buffered.timestamp_ns == left_stop.timestamp_ns
    assert buffered.controllers == left_stop.controllers
    assert buffered.received_monotonic_ns > 0
    assert recorder.values == [
        (None, False, None),
        (None, True, None),
        (True, None, None),
    ]


def test_worker_left_x_stops_final_publish_and_right_a_resumes():
    class Sink:
        def __init__(self):
            self.opened = False
            self.payloads = []

        def open(self):
            self.opened = True

        def publish(self, payload):
            assert self.opened
            self.payloads.append(payload)

        def close(self):
            self.opened = False

    sink = Sink()
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(
            start_locked=False,
            delayed_after_ms=1_000,
            stale_after_ms=2_000,
            stale_action="hold_last",
        ),
        {"rp1_gmr": [sink]},
        lambda reference: {"sequence": reference.sequence_id},
        output_rate_hz=200,
    )
    worker.start()
    try:
        worker.observe(_reference(1))
        _wait_until(lambda: bool(sink.payloads))
        worker.observe_buttons(
            left_primary=False, right_primary=False, right_secondary=False
        )
        worker.observe_buttons(
            left_primary=True, right_primary=False, right_secondary=False
        )
        _wait_until(
            lambda: worker.health_snapshot().state is ReferenceState.MANUAL_STOP
        )
        time.sleep(0.02)
        stopped_count = len(sink.payloads)
        worker.observe(_reference(2))
        time.sleep(0.03)
        assert len(sink.payloads) == stopped_count

        worker.observe_buttons(
            left_primary=False, right_primary=False, right_secondary=False
        )
        worker.observe_buttons(
            left_primary=False, right_primary=True, right_secondary=False
        )
        _wait_until(lambda: len(sink.payloads) > stopped_count)
        assert sink.payloads[-1] == {"sequence": 2}
    finally:
        worker.stop()


def test_blocked_publish_is_not_closed_concurrently_after_stop_timeout():
    class BlockingSink:
        def __init__(self):
            self.opened = False
            self.entered = threading.Event()
            self.release = threading.Event()
            self.close_calls = 0

        def open(self):
            self.opened = True

        def publish(self, _payload):
            self.entered.set()
            self.release.wait(1.0)

        def close(self):
            self.close_calls += 1
            self.opened = False

    sink = BlockingSink()
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(
            start_locked=False, delayed_after_ms=1_000, stale_after_ms=2_000
        ),
        {"rp1_gmr": [sink]},
        lambda reference: {"sequence": reference.sequence_id},
        output_rate_hz=200,
    )
    worker.start()
    worker.observe(_reference(1))
    assert sink.entered.wait(1.0)
    with pytest.raises(TimeoutError, match="did not stop"):
        worker.stop(timeout_s=0.001)
    assert sink.opened
    assert sink.close_calls == 0

    sink.release.set()
    worker.stop(timeout_s=1.0)
    assert not sink.opened
    assert sink.close_calls == 1


def test_left_x_waits_for_inflight_batch_then_blocks_all_future_publish():
    class BlockingSink:
        def __init__(self):
            self.entered = threading.Event()
            self.release = threading.Event()
            self.publish_count = 0

        def open(self):
            pass

        def publish(self, _payload):
            self.publish_count += 1
            self.entered.set()
            self.release.wait(1.0)

        def close(self):
            pass

    sink = BlockingSink()
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(
            start_locked=False, delayed_after_ms=1_000, stale_after_ms=2_000
        ),
        {"rp1_gmr": [sink]},
        lambda reference: {"sequence": reference.sequence_id},
        output_rate_hz=200,
    )
    worker.start()
    worker.observe(_reference(1))
    assert sink.entered.wait(1.0)

    stop_returned = threading.Event()

    def stop_output():
        worker.observe_buttons(
            left_primary=True,
            right_primary=False,
            right_secondary=False,
        )
        stop_returned.set()

    stop_thread = threading.Thread(target=stop_output)
    stop_thread.start()
    assert not stop_returned.wait(0.01)
    sink.release.set()
    assert stop_returned.wait(1.0)
    stopped_count = sink.publish_count
    time.sleep(0.03)
    assert sink.publish_count == stopped_count
    assert worker.health_snapshot().state is ReferenceState.MANUAL_STOP
    worker.stop()
    stop_thread.join(timeout=1.0)


def _full_reference(sequence: int) -> RobotReference:
    return RobotReference(
        sequence_id=sequence,
        source_timestamp_ns=sequence * 10,
        processor="rp1_gmr",
        root_position=[0.0, 0.0, 0.9],
        root_orientation=[1.0, 0.0, 0.0, 0.0],
        joint_position=[0.5] * 28,
    )


class _MemorySink:
    def __init__(self):
        self.payloads = []
        self.times = []

    def open(self):
        pass

    def publish(self, payload):
        self.payloads.append(payload)
        self.times.append(time.monotonic())

    def close(self):
        pass


_OPEN = (8000, 0, 0, 0, 0, 0)
_GRIP = (8000, 5000, 5000, 5000, 5000, 5000)
_HANDS = ("rp_hand_left", "rp_hand_right")


def _deploy_worker(
    *,
    publish_mode="fixed_rate",
    output_rate_hz=200.0,
    transition_steps=2,
    hands=("rp_hand_left",),
    hand_transition_s=0.03,
    open_on_stop=True,
):
    sinks = {name: _MemorySink() for name in ("rp1_gmr", *hands)}
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(delayed_after_ms=50, stale_after_ms=100, stale_action="stop"),
        {name: [sink] for name, sink in sinks.items()},
        TeleopPipeline._encode_reference,
        output_rate_hz=output_rate_hz,
        publish_mode=publish_mode,
        deploy_policy=DeployReferencePolicy(
            processor="rp1_gmr",
            idle_root_position=(0.0, 0.0, 0.78),
            idle_root_orientation=(1.0, 0.0, 0.0, 0.0),
            idle_joint_position=[0.0] * 28,
            transition_steps=transition_steps,
        ),
        hand_supervisors={
            name: ReferenceSupervisor(
                delayed_after_ms=50, stale_after_ms=100, stale_action="stop"
            )
            for name in hands
        },
        hand_policies={
            name: HandOutputPolicy(
                _OPEN, transition_s=hand_transition_s, open_on_stop=open_on_stop
            )
            for name in hands
        },
    )
    if len(hands) == 2:
        return worker, *sinks.values()
    return worker, sinks["rp1_gmr"], sinks[hands[0]]


def _hand_reference(sequence, side="left", counts=_GRIP):
    return RobotReference(
        sequence_id=sequence,
        source_timestamp_ns=sequence * 10,
        processor=f"rp_hand_{side}",
        joint_position=counts,
        metadata={"side": side, "counts": counts},
    )


def _counts(sink):
    """What the robot receives, and proof that both payload fields agree."""

    payload = sink.payloads[-1]
    assert payload["metadata"]["counts"] == payload["joint_position"]
    return tuple(payload["joint_position"])


class _Feeder:
    """Feed the body and the given hands every 10 ms."""

    def __init__(self, worker, sides=("left",)):
        self.worker = worker
        self.sides = sides
        self.sequence = 0

    def __call__(self, count=10, *, body=True, sides=None):
        for _ in range(count):
            self.sequence += 1
            if body:
                self.worker.observe(_full_reference(self.sequence))
            for side in self.sides if sides is None else sides:
                self.worker.observe(_hand_reference(self.sequence, side))
            time.sleep(0.01)


def _press(worker, **pressed):
    for level in (False, True, False):
        worker.observe_buttons(**{
            "right_primary": False, "right_secondary": False, "left_primary": False,
            **{name: level for name in pressed},
        })


def test_deploy_always_publishes_and_returns_to_stand_after_a_loss():
    worker, body, _hand = _deploy_worker()
    feed = _Feeder(worker)
    worker.start()
    try:
        feed()
        assert body.payloads[-1]["root_position"] == [0.0, 0.0, 0.78]
        _press(worker, right_primary=True)
        feed()
        assert body.payloads[-1]["joint_position"] == [0.5] * 28

        # The stream is lost: the pose returns to stand and never stops.
        time.sleep(0.2)
        assert body.payloads[-1]["joint_position"] == [0.0] * 28
        count = len(body.payloads)
        # Data alone does not make the robot follow again.
        feed()
        assert len(body.payloads) > count
        assert body.payloads[-1]["joint_position"] == [0.0] * 28

        _press(worker, right_primary=True)
        feed()
        assert body.payloads[-1]["joint_position"] == [0.5] * 28
    finally:
        worker.stop()
    assert max(b - a for a, b in zip(body.times, body.times[1:])) < 0.1


@pytest.mark.parametrize("publish_mode", ["fixed_rate", "event_driven"])
def test_hand_is_open_until_a_then_follows_and_opens_again_on_x(publish_mode):
    worker, body, hand = _deploy_worker(publish_mode=publish_mode)
    feed = _Feeder(worker)
    worker.start()
    try:
        # Open even before the first data and before A.
        _wait_until(lambda: len(hand.payloads) > 3)
        assert _counts(hand) == _OPEN
        feed()
        assert {tuple(p["joint_position"]) for p in hand.payloads} == {_OPEN}

        _press(worker, right_primary=True)
        feed()
        assert _counts(hand) == _GRIP
        # The blend passes through values in between.
        fingers = [p["joint_position"][1] for p in hand.payloads]
        assert any(0 < value < 5000 for value in fingers)

        _press(worker, left_primary=True)
        feed()
        assert _counts(hand) == _OPEN
    finally:
        worker.stop()


def test_hold_option_sends_nothing_while_stopped():
    worker, _body, hand = _deploy_worker(open_on_stop=False)
    feed = _Feeder(worker)
    worker.start()
    try:
        feed()
        assert hand.payloads == []
        _press(worker, right_primary=True)
        feed()
        assert _counts(hand) == _GRIP
        _press(worker, left_primary=True)
        stopped = len(hand.payloads)
        feed()
        assert len(hand.payloads) == stopped
    finally:
        worker.stop()


@pytest.mark.parametrize("reason", ["silent", "bad sample"])
def test_one_lost_hand_leaves_the_body_and_the_other_hand_alone(reason):
    worker, body, left, right = _deploy_worker(hands=_HANDS)
    feed = _Feeder(worker, ("left", "right"))
    worker.start()
    try:
        feed()
        _press(worker, right_primary=True)
        feed()
        assert _counts(left) == _counts(right) == _GRIP

        if reason == "bad sample":
            worker.mark_hand_lost("rp_hand_left")
        else:
            feed(12, sides=("right",))
        time.sleep(0.01)
        lost, others = len(left.payloads), (len(body.payloads), len(right.payloads))
        # Good data alone does not move the hand again.
        feed()
        assert len(left.payloads) == lost
        assert _counts(left) == _GRIP
        assert len(body.payloads) > others[0] and len(right.payloads) > others[1]

        body_release = worker.supervisor.decide().release_id
        right_release = worker.hand_supervisors["rp_hand_right"].decide().release_id
        assert worker.request_start() is None
        feed()
        assert len(left.payloads) > lost
        assert worker.supervisor.decide().release_id == body_release
        assert (
            worker.hand_supervisors["rp_hand_right"].decide().release_id == right_release
        )
        # X opens a hand that had been lost, too.
        worker.mark_hand_lost("rp_hand_left")
        worker.request_stop()
        feed()
        assert _counts(left) == _OPEN
    finally:
        worker.stop()


def test_body_loss_does_not_stop_the_hands():
    worker, body, hand = _deploy_worker()
    feed = _Feeder(worker)
    worker.start()
    try:
        feed()
        _press(worker, right_primary=True)
        feed()
        feed(20, body=False)
        assert body.payloads[-1]["joint_position"] == [0.0] * 28
        count = len(hand.payloads)
        feed(3, body=False)
        assert len(hand.payloads) > count
        assert _counts(hand) == _GRIP
    finally:
        worker.stop()


@pytest.mark.parametrize("pad", [False, True])
def test_a_refused_by_the_body_does_not_start_the_hands(pad):
    worker, _body, _hand = _deploy_worker()
    worker.observe(_hand_reference(1))
    if pad:
        _press(worker, right_primary=True)
    else:
        assert worker.request_start() is not None
    assert not worker.hand_supervisors["rp_hand_left"].released


def test_a_refused_and_still_held_does_not_start_a_hand_later():
    worker, _body, _hand = _deploy_worker()
    hand = worker.hand_supervisors["rp_hand_left"]

    def pad(a):
        worker.observe_buttons(right_primary=a, right_secondary=False)

    pad(False)
    pad(True)
    # Another control starts the body while the pad A stays down.
    worker.observe(_full_reference(1))
    assert worker.request_start() is None
    worker.observe(_hand_reference(1))
    pad(True)
    assert worker.supervisor.released and not hand.released
    pad(False)
    pad(True)
    assert hand.released


def test_a_after_a_bad_hand_sample_needs_a_new_good_one():
    worker, _body, _hand = _deploy_worker()
    hand = worker.hand_supervisors["rp_hand_left"]
    worker.observe(_full_reference(1))
    worker.observe(_hand_reference(1))
    worker.mark_hand_lost("rp_hand_left")
    assert worker.request_start() is None
    assert worker.supervisor.released and not hand.released
    worker.observe(_hand_reference(2))
    assert worker.request_start() is None
    assert hand.released


def test_event_driven_hand_finishes_the_blend_and_then_only_forwards():
    worker, _body, hand = _deploy_worker(publish_mode="event_driven")
    worker.start()
    try:
        worker.observe(_full_reference(1))
        worker.observe(_hand_reference(1))
        assert worker.request_start() is None
        # One command only: the clock still carries the blend to its end.
        _wait_until(lambda: _counts(hand) == _GRIP, timeout_s=0.09)
        settled = len(hand.payloads)
        time.sleep(0.02)
        assert len(hand.payloads) == settled
    finally:
        worker.stop()


def test_event_driven_blend_stays_on_the_body_clock():
    worker, _body, hand = _deploy_worker(
        publish_mode="event_driven", output_rate_hz=50.0, hand_transition_s=0.3
    )
    worker.start()
    try:
        feed = _Feeder(worker)
        feed(2)
        assert worker.request_start() is None
        before = len(hand.payloads)
        started = time.monotonic()
        # Input at 100 Hz, twice the output rate.
        feed(25)
        sent = [t for t in hand.times[before:] if t - started < 0.25]
    finally:
        worker.stop()
    assert 5 <= len(sent) <= 14


def test_event_driven_deploy_sends_hands_at_once_and_keeps_the_body_clock():
    # A 10 Hz body clock makes the difference unmistakable.
    worker, body, hand = _deploy_worker(publish_mode="event_driven", output_rate_hz=10.0)
    worker.start()
    try:
        feed = _Feeder(worker)
        feed(1)
        assert worker.request_start() is None
        feed(25)
        delays = []
        for sequence in range(100, 140):
            worker.observe(_full_reference(sequence))
            sent = time.monotonic()
            worker.observe(_hand_reference(sequence))
            _wait_until(lambda: hand.payloads and hand.payloads[-1]["sequence_id"] == sequence)
            delays.append(hand.times[-1] - sent)
            time.sleep(0.01)
    finally:
        worker.stop()
    assert sorted(delays)[len(delays) // 2] < 0.02
    gaps = [b - a for a, b in zip(body.times, body.times[1:])]
    assert min(gaps) > 0.05


def test_non_finite_hand_command_is_dropped():
    worker, _body, hand = _deploy_worker()
    worker.observe(_full_reference(1))
    worker.request_start()
    assert not worker.observe(_hand_reference(1, counts=(float("nan"),) * 6))
    worker._publish_cycle()
    assert _counts(hand) == _OPEN


def test_sink_failure_reaches_the_main_loop():
    class BrokenSink(_MemorySink):
        def publish(self, _payload):
            raise RuntimeError("output transport failed")

    worker, _body, _hand = _deploy_worker()
    worker.routes = {"rp1_gmr": [BrokenSink()]}
    with pytest.raises(RuntimeError, match="output worker failed"):
        worker.start()
        _wait_until(lambda: worker.error is not None)
        worker.raise_if_failed()


def test_waiting_operator_is_told_to_press_a(capsys):
    worker, _body, _hand = _deploy_worker()
    feed = _Feeder(worker)
    worker.start()
    try:
        feed(5)
        _press(worker, right_primary=True)
        feed(5)
    finally:
        worker.stop()
    printed = capsys.readouterr().out
    assert "WAIT_START; final output stand pose; ready, press A to start" in printed
    assert "LIVE; final output following" in printed


def test_stop_gets_through_while_a_sink_is_slower_than_the_period():
    worker, body, _hand = _deploy_worker(output_rate_hz=50.0)
    publish = body.publish

    def slow(payload):
        time.sleep(0.03)
        publish(payload)

    body.publish = slow
    worker.start()
    try:
        waits = []
        for _ in range(12):
            started = time.monotonic()
            worker.request_stop()
            waits.append(time.monotonic() - started)
            time.sleep(0.005)
    finally:
        worker.stop()
    assert max(waits) < 0.15


def test_blocked_terminal_does_not_delay_output(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(
        "builtins.print", lambda *_args, **_kwargs: release.wait(2.0)
    )
    worker, body, _hand = _deploy_worker()
    worker.start()
    try:
        _wait_until(lambda: len(body.payloads) > 5)
    finally:
        release.set()
        worker.stop()


def test_controller_actions_can_be_delegated_while_keyboard_stop_stays_local():
    from dataclasses import replace
    from types import SimpleNamespace
    config = _supervised_config()
    config = replace(config, supervision={**config.supervision, "controller_stop": False})
    runner = UnifiedTeleopRunner(config)
    observed, source_samples = [], []
    stops = []
    runner._supervisor_worker = SimpleNamespace(
        observe_buttons=lambda **values: observed.append(values),
        request_stop=lambda: stops.append(1),
    )
    runner._source_sinks = [SimpleNamespace(on_source_sample=source_samples.append)]
    frame = SourceFrame(timestamp_ns=1, controllers={"left": {"primary_button": True}})
    runner._observe_pad_buttons(frame)
    assert observed[-1]["left_primary"] is None
    assert source_samples == [frame]
    runner._keyboard.handle_key("x")
    assert stops == [1]


@pytest.mark.parametrize("publish_mode", ["event_driven", "fixed_rate"])
def test_managed_expiry_without_server_ticks_finishes_body_and_hand_blends(publish_mode):
    from roboparty_teleop.control import TeleopController

    worker, body, left, right = _deploy_worker(hands=_HANDS, publish_mode=publish_mode)
    worker._managed = True
    worker.set_publish_enabled(False)
    worker._publish_cycle()
    body.payloads.clear()
    left.payloads.clear()
    right.payloads.clear()
    now = [0.0]
    c = TeleopController(worker, source="pico", lease_timeout_s=1.5, monotonic=lambda: now[0])
    assert c.handle({"cmd": "lease", "args": {"action": "acquire", "token": "rd"}})["ok"]
    feed = _Feeder(worker, ("left", "right"))
    worker.start()
    try:
        feed(3)
        assert not body.payloads and not left.payloads and not right.payloads
        assert c.handle({"cmd": "publish", "args": {"enabled": True, "token": "rd"}})["ok"]
        feed(3)
        assert c.handle({"cmd": "follow", "args": {"token": "rd"}})["ok"]
        feed(6)
        assert _counts(left) == _counts(right) == _GRIP
        assert c.snapshot()["hands"]["left"]["fresh"]
        worker.mark_hand_lost("rp_hand_left")
        snap = c.snapshot()
        assert not snap["hands"]["left"]["fresh"] and snap["hands"]["right"]["fresh"]
        assert worker.request_follow() is not None
        feed(2)
        assert not worker.hand_supervisors["rp_hand_left"].released
        assert worker.request_follow() is None
        feed(5)
        now[0] = 2.0  # no control server thread to run the expiry check
        feed(8)
        assert not worker.publish_enabled and not worker.publish_off_pending
        assert _counts(left) == _counts(right) == _OPEN
        assert body.payloads[-1]["joint_position"] == [0.0] * 28
        sizes = [len(s.payloads) for s in (body, left, right)]
        feed(5)
        assert sizes == [len(s.payloads) for s in (body, left, right)]
    finally:
        worker.stop()
