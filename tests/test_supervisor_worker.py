from __future__ import annotations

import threading
import time

import pytest

from roboparty_teleop.config import TeleopConfig
from roboparty_teleop.deploy import DeployReferencePolicy
from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.runtime import (
    ReferenceState,
    ReferenceSupervisor,
    SupervisedOutputWorker,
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

        # A can be requested while stale; a genuinely new raw reference is
        # still required before final output resumes.
        assert not worker.observe_buttons(
            right_primary=False, right_secondary=False
        )
        assert not worker.observe_buttons(
            right_primary=True, right_secondary=False
        )
        worker.observe(_reference(2))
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
        command_gate="always",
        supervision={
            "enabled": True,
            "output_rate_hz": 50,
            "delayed_after_ms": 100,
            "stale_after_ms": 200,
            "stale_action": "stop",
        },
    )


def test_supervised_runner_removes_final_sinks_from_gmr_pipeline():
    runner = UnifiedTeleopRunner(_supervised_config())
    assert runner.pipeline.sinks == {}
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
    runner._produce_supervised_references(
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
    runner._buffer_supervised_callback_frame(released)
    runner._buffer_supervised_callback_frame(pressed)
    runner._buffer_supervised_callback_frame(left_stop)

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
        ReferenceSupervisor(delayed_after_ms=1_000, stale_after_ms=2_000),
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
        ReferenceSupervisor(delayed_after_ms=1_000, stale_after_ms=2_000),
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


def test_deploy_policy_keeps_publishing_idle_when_supervisor_would_stop():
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
    policy = DeployReferencePolicy(
        processor="rp1_gmr",
        idle_root_position=(0.0, 0.0, 0.78),
        idle_root_orientation=(1.0, 0.0, 0.0, 0.0),
        idle_joint_position=[0.0] * 28,
        transition_steps=0,
        source_timeout_ms=1000.0,
    )
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(
            delayed_after_ms=20,
            stale_after_ms=50,
            stale_action="stop",
        ),
        {"rp1_gmr": [sink]},
        lambda reference: {
            "processor": reference.processor,
            "root_position": list(reference.root_position),
            "root_orientation": list(reference.root_orientation),
            "joint_position": list(reference.joint_position),
        },
        output_rate_hz=200,
        deploy_policy=policy,
    )
    worker.start()
    try:
        _wait_until(lambda: bool(sink.payloads))
        idle = sink.payloads[-1]
        assert idle["root_position"] == [0.0, 0.0, 0.78]
        assert idle["joint_position"] == [0.0] * 28
        worker.observe(_full_reference(1))
        worker.observe_buttons(
            right_primary=False, right_secondary=False, left_primary=False
        )
        worker.observe_buttons(
            right_primary=True, right_secondary=False, left_primary=False
        )
        _wait_until(lambda: sink.payloads[-1]["joint_position"] == [0.5] * 28)
        _wait_until(lambda: worker.health_snapshot().state is ReferenceState.STALE)
        stale_count = len(sink.payloads)
        time.sleep(0.03)
        assert len(sink.payloads) > stale_count
        assert sink.payloads[-1]["root_position"][2] == 0.9
    finally:
        worker.stop()


def test_deploy_hands_publish_only_while_following_and_recover_after_stall():
    from dataclasses import replace

    class Sink:
        def __init__(self):
            self.payloads = []

        def open(self):
            pass

        def publish(self, payload):
            self.payloads.append(payload)

        def close(self):
            pass

    body, hand = Sink(), Sink()
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(delayed_after_ms=50, stale_after_ms=100, stale_action="stop"),
        {"rp1_gmr": [body], "rp_hand_left": [hand]},
        lambda reference: {
            "processor": reference.processor,
            "sequence": reference.sequence_id,
            "root_position": list(reference.root_position),
            "root_orientation": list(reference.root_orientation),
            "joint_position": list(reference.joint_position),
        },
        output_rate_hz=200,
        deploy_policy=DeployReferencePolicy(
            processor="rp1_gmr",
            idle_root_position=(0.0, 0.0, 0.78),
            idle_root_orientation=(1.0, 0.0, 0.0, 0.0),
            idle_joint_position=[0.0] * 28,
            transition_steps=2,
            source_timeout_ms=100.0,
        ),
    )
    sequence = 0

    def feed(count=10):
        nonlocal sequence
        for _ in range(count):
            sequence += 1
            worker.observe(_full_reference(sequence))
            worker.observe(replace(_full_reference(sequence), processor="rp_hand_left"))
            time.sleep(0.01)

    def press(**pressed):
        for level in (False, True, False):
            worker.observe_buttons(**{
                "right_primary": False, "right_secondary": False, "left_primary": False,
                **{name: level for name in pressed},
            })

    worker.start()
    try:
        feed()
        assert body.payloads and not hand.payloads

        press(right_primary=True)
        first_followed = sequence
        feed()
        assert hand.payloads
        assert hand.payloads[0]["sequence"] >= first_followed

        press(left_primary=True)
        stopped = len(hand.payloads)
        feed()
        assert len(hand.payloads) == stopped

        press(right_primary=True)
        feed()
        worker.mark_stale()
        time.sleep(0.15)
        stalled = len(hand.payloads)
        feed()
        assert len(hand.payloads) == stalled

        press(right_primary=True)
        feed()
        assert len(hand.payloads) > stalled
    finally:
        worker.stop()


def test_controller_actions_can_be_delegated_while_keyboard_stop_stays_local():
    from dataclasses import replace
    from types import SimpleNamespace
    config = _supervised_config()
    config = replace(config, supervision={**config.supervision, "controller_stop": False})
    runner = UnifiedTeleopRunner(config)
    observed, source_samples = [], []
    runner._supervisor_worker = SimpleNamespace(observe_buttons=lambda **values: observed.append(values))
    runner._source_sinks = [SimpleNamespace(on_source_sample=source_samples.append)]
    frame = SourceFrame(timestamp_ns=1, controllers={"left": {"primary_button": True}})
    runner._observe_supervisor_buttons(frame)
    assert observed[-1]["left_primary"] is False
    assert source_samples == [frame]
    runner._keyboard = SimpleNamespace(left_primary=True, right_primary=False)
    runner._observe_button_levels(frame)
    assert observed[-1]["left_primary"] is True
