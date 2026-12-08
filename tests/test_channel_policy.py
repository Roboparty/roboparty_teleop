from __future__ import annotations

from pathlib import Path
import threading
import time

import pytest

from roboparty_teleop.config import TeleopConfig, TeleopValidationError, load_config
from roboparty_teleop.deploy import DeployReferencePolicy
from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runtime import (
    ChannelConfig,
    ChannelState,
    ControlEvent,
    MultiChannelPolicy,
    ReferenceSupervisor,
    SupervisedOutputWorker,
)


class _FakeClock:
    def __init__(self, start_ns: int = 1_000_000_000) -> None:
        self.now_ns = start_ns

    def __call__(self) -> int:
        return self.now_ns

    def advance_ms(self, ms: float) -> int:
        self.now_ns += int(ms * 1_000_000)
        return self.now_ns


# --- MultiChannelPolicy tests ---


def test_multichannel_independent_timeout_isolation_and_recovery_latch():
    clock = _FakeClock()
    policy = MultiChannelPolicy(
        {
            "body": ChannelConfig("body", timeout_ms=100.0),
            "left_hand": ChannelConfig("left_hand", timeout_ms=50.0),
            "right_hand": ChannelConfig("right_hand", timeout_ms=200.0),
        },
        clock_ns=clock,
    )

    # Initially all channels are WAITING and disallowed
    d0 = policy.evaluate()
    assert d0.lease_ns == 0
    for ch in ("body", "left_hand", "right_hand"):
        assert d0.allowed[ch] is False
        assert d0.payloads[ch] is None
        assert d0.health[ch].state is ChannelState.WAITING

    # Observe all three channels at t=0
    policy.observe("body", {"q": [1.0]})
    policy.observe("left_hand", {"q": [2.0]})
    policy.observe("right_hand", {"q": [3.0]})

    d1 = policy.evaluate()
    assert d1.allowed["body"] is True
    assert d1.allowed["left_hand"] is True
    assert d1.allowed["right_hand"] is True
    assert d1.payloads["body"] == {"q": [1.0]}
    assert d1.payloads["left_hand"] == {"q": [2.0]}
    assert d1.payloads["right_hand"] == {"q": [3.0]}
    # Lease is the earliest expiry: left_hand at t=0 + 50ms
    assert d1.lease_ns == clock.now_ns + 50_000_000

    # PolicyDecision mappings must be immutable
    with pytest.raises(TypeError):
        d1.allowed["body"] = False  # type: ignore[index]

    # Advance 60ms: left_hand times out, body & right_hand remain LIVE
    clock.advance_ms(60.0)
    d2 = policy.evaluate()
    assert d2.health["left_hand"].state is ChannelState.STALE
    assert d2.health["left_hand"].recovery_pending is True
    assert d2.allowed["left_hand"] is False
    assert d2.payloads["left_hand"] is None
    assert d2.health["body"].state is ChannelState.LIVE
    assert d2.allowed["body"] is True
    assert d2.health["right_hand"].state is ChannelState.LIVE
    assert d2.allowed["right_hand"] is True

    # Fresh left_hand sample arrives while latched -> still blocked until A
    policy.observe("left_hand", {"q": [2.5]})
    d3 = policy.evaluate()
    assert d3.health["left_hand"].state is ChannelState.STALE
    assert d3.health["left_hand"].recovery_pending is True
    assert d3.allowed["left_hand"] is False
    assert d3.allowed["body"] is True

    # Press A -> clears latch on fresh left_hand
    policy.press_a()
    d4 = policy.evaluate()
    assert d4.health["left_hand"].state is ChannelState.LIVE
    assert d4.health["left_hand"].recovery_pending is False
    assert d4.allowed["left_hand"] is True
    assert d4.payloads["left_hand"] == {"q": [2.5]}


def test_multichannel_fault_isolation_and_partial_recovery():
    clock = _FakeClock()
    events: list[ControlEvent] = []
    policy = MultiChannelPolicy(
        {
            "body": 200.0,
            "left_hand": 200.0,
            "right_hand": ChannelConfig("right_hand", timeout_ms=200.0, enabled=False),
        },
        fast_control_callback=events.append,
        clock_ns=clock,
    )

    policy.observe("body", "b1")
    policy.observe("left_hand", "l1")
    policy.observe("right_hand", "r1")

    d0 = policy.evaluate()
    assert d0.allowed["body"] is True
    assert d0.allowed["left_hand"] is True
    assert d0.allowed["right_hand"] is False
    assert d0.health["right_hand"].state is ChannelState.STOPPED

    # Fault left_hand -> body remains unaffected
    policy.report_fault("left_hand", "ik_diverged")
    assert events[-1].kind == "channel_fault"
    assert events[-1].detail == "left_hand:ik_diverged"

    d1 = policy.evaluate()
    assert d1.health["left_hand"].state is ChannelState.FAULTED
    assert d1.health["left_hand"].fault_reason == "ik_diverged"
    assert d1.allowed["left_hand"] is False
    assert d1.payloads["left_hand"] is None
    assert d1.health["body"].state is ChannelState.LIVE
    assert d1.allowed["body"] is True

    # Pressing A while left_hand is still actively faulted does NOT clear left_hand
    policy.press_a()
    d2 = policy.evaluate()
    assert d2.health["left_hand"].state is ChannelState.FAULTED
    assert d2.allowed["left_hand"] is False
    assert d2.allowed["body"] is True

    # New left_hand observation clears fault_active, then A resumes it
    policy.observe("left_hand", "l2")
    assert policy.evaluate().allowed["left_hand"] is False
    policy.press_a()
    d3 = policy.evaluate()
    assert d3.health["left_hand"].state is ChannelState.LIVE
    assert d3.health["left_hand"].fault_reason is None
    assert d3.allowed["left_hand"] is True
    assert d3.payloads["left_hand"] == "l2"


def test_multichannel_axe_gating_and_fast_control_callback_reentrancy():
    clock = _FakeClock()
    seen_events: list[tuple[str, str | None, bool, bool]] = []

    def on_control(event: ControlEvent) -> None:
        # Calling evaluate() inside callback verifies callback runs outside lock.
        snap = policy.evaluate()
        seen_events.append((event.kind, event.detail, snap.manual_stop, snap.publish_enabled))

    policy = MultiChannelPolicy(
        {"body": 200.0, "left_hand": 200.0},
        initial_publish_enabled=True,
        fast_control_callback=on_control,
        clock_ns=clock,
    )
    policy.observe("body", "b1")
    policy.observe("left_hand", "l1")

    # E rising edge toggles publish_enabled off; holding E does not toggle again
    ev1 = policy.observe_controls(toggle_e=True)
    assert len(ev1) == 1 and ev1[0].kind == "toggle_publish" and ev1[0].detail == "disabled"
    assert policy.publish_enabled is False
    d_disabled = policy.evaluate()
    assert d_disabled.publish_enabled is False
    assert d_disabled.health["body"].state is ChannelState.LIVE
    assert d_disabled.allowed["body"] is False
    assert d_disabled.payloads["body"] is None

    # Held E -> no edge
    assert policy.observe_controls(toggle_e=True) == []
    assert policy.publish_enabled is False

    # Release E, press E again -> publish_enabled back on
    assert policy.observe_controls(toggle_e=False) == []
    ev2 = policy.observe_controls(toggle_e=True)
    assert len(ev2) == 1 and ev2[0].detail == "enabled"
    assert policy.evaluate().allowed["body"] is True

    # X rising edge -> manual_stop blocks all channels
    ev_x = policy.observe_controls(stop_x=True, arm_a=True)
    # Because X is held, A must NOT un-stop
    assert [e.kind for e in ev_x] == ["manual_stop"]
    d_stopped = policy.evaluate()
    assert d_stopped.manual_stop is True
    assert d_stopped.health["body"].state is ChannelState.STOPPED
    assert d_stopped.allowed["body"] is False

    # Release X and A, then press A -> resumes all healthy channels
    policy.observe_controls(stop_x=False, arm_a=False)
    ev_a = policy.observe_controls(arm_a=True)
    assert [e.kind for e in ev_a] == ["arm"]
    d_resumed = policy.evaluate()
    assert d_resumed.manual_stop is False
    assert d_resumed.allowed["body"] is True
    assert d_resumed.allowed["left_hand"] is True

    assert [item[0] for item in seen_events] == [
        "toggle_publish",
        "toggle_publish",
        "manual_stop",
        "arm",
    ]


# --- SupervisedOutputWorker event_driven vs fixed_rate tests ---


def _make_ref(seq: int) -> RobotReference:
    return RobotReference(
        sequence_id=seq,
        source_timestamp_ns=seq * 10,
        processor="rp1_gmr",
        joint_position=[float(seq)],
    )


def test_supervisor_worker_event_driven_wakes_immediately_vs_fixed_rate():
    class RecordingSink:
        def __init__(self) -> None:
            self.events: list[tuple[int, float]] = []
            self.got_seq2 = threading.Event()

        def open(self) -> None:
            pass

        def publish(self, payload: dict[str, int]) -> None:
            now = time.perf_counter()
            self.events.append((payload["sequence"], now))
            if payload["sequence"] == 2:
                self.got_seq2.set()

        def close(self) -> None:
            pass

    # Use a slow fallback rate (2 Hz = 500ms period) so fixed_rate vs event_driven is unmistakable.
    ed_sink = RecordingSink()
    ed_worker = SupervisedOutputWorker(
        ReferenceSupervisor(delayed_after_ms=500, stale_after_ms=1000),
        {"rp1_gmr": [ed_sink]},
        lambda ref: {"sequence": ref.sequence_id},
        output_rate_hz=2.0,
        publish_mode="event_driven",
    )
    ed_worker.start()
    try:
        # Let worker enter its wait(0.5)
        time.sleep(0.03)
        t0 = time.perf_counter()
        ed_worker.observe(_make_ref(2))
        assert ed_sink.got_seq2.wait(timeout=0.5)
        latency_ms = (ed_sink.events[-1][1] - t0) * 1000.0
        # Event-driven wakeup should be sub-ms (allow generous 25ms margin for CI jitter,
        # still 20x faster than the 500ms fixed_rate period).
        assert latency_ms < 25.0
    finally:
        ed_worker.stop()

    # In fixed_rate mode at 2 Hz, observing right after a tick waits ~500ms.
    fr_sink = RecordingSink()
    fr_worker = SupervisedOutputWorker(
        ReferenceSupervisor(delayed_after_ms=500, stale_after_ms=1000),
        {"rp1_gmr": [fr_sink]},
        lambda ref: {"sequence": ref.sequence_id},
        output_rate_hz=2.0,
        publish_mode="fixed_rate",
    )
    fr_worker.start()
    try:
        time.sleep(0.03)
        t0 = time.perf_counter()
        fr_worker.observe(_make_ref(2))
        assert fr_sink.got_seq2.wait(timeout=1.0)
        fixed_latency_ms = (fr_sink.events[-1][1] - t0) * 1000.0
        assert fixed_latency_ms > 100.0
    finally:
        fr_worker.stop()


def test_supervisor_worker_rejects_invalid_publish_mode_and_deploy_combo():
    sup = ReferenceSupervisor()
    with pytest.raises(ValueError, match="publish_mode"):
        SupervisedOutputWorker(
            sup,
            {},
            lambda ref: {},
            output_rate_hz=50.0,
            publish_mode="polling",
        )
    deploy_policy = DeployReferencePolicy(
        processor="rp1_gmr",
        idle_root_position=(0.0, 0.0, 0.8),
        idle_root_orientation=(1.0, 0.0, 0.0, 0.0),
        idle_joint_position=(0.0,) * 24,
    )
    with pytest.raises(ValueError, match="event_driven"):
        SupervisedOutputWorker(
            sup,
            {},
            lambda ref: {},
            output_rate_hz=50.0,
            publish_mode="event_driven",
            deploy_policy=deploy_policy,
        )


# --- Config validation tests for supervision.publish_mode & channels YAML ---


_BASE_PROCESSOR_OPTIONS = {
    "rp1_gmr": {
        "robot_xml": "/tmp/rp1.xml",
        "ik_config": "/tmp/rp1_ik.json",
    }
}


def test_config_publish_mode_and_channels_yaml_validation(tmp_path: Path):
    cfg_path = tmp_path / "teleop_channels.yaml"
    cfg_path.write_text(
        """
input:
  source: xrobot
  rate_hz: 60
  components: [head, controllers, body, hands]
safety:
  freshness_timeout_ms: 150
  command_gate: always
processing:
  retarget: true
  processors: [rp1_gmr]
  options:
    rp1_gmr:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/rp1_ik.json
supervision:
  enabled: true
  output_rate_hz: 50
  publish_mode: event_driven
outputs:
  - type: sim2real_zmq
    processor: rp1_gmr
    endpoint: tcp://127.0.0.1:5556
channels:
  body:
    enabled: true
    retargeter: gmr
    execution: inproc
    timeout_ms: 120
    options:
      ik_solver: mink
  left_hand:
    retargeter: dexpilot
    execution: spawn
  right_hand:
    enabled: false
    retargeter: none
    execution: external_python
    timeout_ms: 250
""",
        encoding="utf-8",
    )

    cfg = load_config(cfg_path)
    assert cfg.supervision["publish_mode"] == "event_driven"
    assert cfg.channels["body"] == {
        "enabled": True,
        "retargeter": "gmr",
        "execution": "inproc",
        "timeout_ms": 120.0,
        "options": {"ik_solver": "mink"},
    }
    assert cfg.channels["left_hand"] == {
        "enabled": True,
        "retargeter": "dexpilot",
        "execution": "spawn",
        "timeout_ms": 150.0,  # defaulted from freshness_timeout_ms
        "options": {},
    }
    assert cfg.channels["right_hand"]["enabled"] is False
    assert cfg.channels["right_hand"]["execution"] == "external_python"
    assert cfg.channels["right_hand"]["timeout_ms"] == 250.0


def test_config_rejects_invalid_publish_mode_and_channels():
    # Default channels is empty mapping
    base = TeleopConfig(processor_options=_BASE_PROCESSOR_OPTIONS)
    assert base.channels == {}
    assert base.supervision.get("publish_mode", "fixed_rate") == "fixed_rate"

    # Unknown publish_mode
    with pytest.raises(TeleopValidationError, match="supervision.publish_mode"):
        TeleopConfig(
            processor_options=_BASE_PROCESSOR_OPTIONS,
            supervision={"publish_mode": "invalid"},
        )

    # event_driven rejected when deploy.enabled is true
    with pytest.raises(TeleopValidationError, match="event_driven"):
        TeleopConfig(
            processor_options=_BASE_PROCESSOR_OPTIONS,
            supervision={"publish_mode": "event_driven"},
            deploy={"enabled": True},
        )

    # Unknown channel name
    with pytest.raises(TeleopValidationError, match="unsupported channel"):
        TeleopConfig(
            processor_options=_BASE_PROCESSOR_OPTIONS,
            channels={"head": {"retargeter": "none"}},
        )

    # Unknown channel field
    with pytest.raises(TeleopValidationError, match="unsupported channels.body options"):
        TeleopConfig(
            processor_options=_BASE_PROCESSOR_OPTIONS,
            channels={"body": {"unknown_key": 1}},
        )

    # Invalid retargeter
    with pytest.raises(TeleopValidationError, match="channels.body.retargeter"):
        TeleopConfig(
            processor_options=_BASE_PROCESSOR_OPTIONS,
            channels={"body": {"retargeter": "bogus"}},
        )

    # Invalid execution
    with pytest.raises(TeleopValidationError, match="channels.body.execution"):
        TeleopConfig(
            processor_options=_BASE_PROCESSOR_OPTIONS,
            channels={"body": {"execution": "thread"}},
        )

    # Non-positive or bool timeout_ms
    with pytest.raises(TeleopValidationError, match="timeout_ms"):
        TeleopConfig(
            processor_options=_BASE_PROCESSOR_OPTIONS,
            channels={"body": {"timeout_ms": 0}},
        )
    with pytest.raises(TeleopValidationError, match="timeout_ms"):
        TeleopConfig(
            processor_options=_BASE_PROCESSOR_OPTIONS,
            channels={"body": {"timeout_ms": True}},
        )
