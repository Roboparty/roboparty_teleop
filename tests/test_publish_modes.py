from __future__ import annotations

from pathlib import Path
import threading
import time

import pytest

from roboparty_teleop.config import TeleopConfig, TeleopValidationError, load_config
from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runtime import ReferenceSupervisor, SupervisedOutputWorker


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
        ReferenceSupervisor(
            start_locked=False, delayed_after_ms=500, stale_after_ms=1000
        ),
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
        ReferenceSupervisor(
            start_locked=False, delayed_after_ms=500, stale_after_ms=1000
        ),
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


def test_supervisor_worker_rejects_invalid_publish_mode():
    sup = ReferenceSupervisor()
    with pytest.raises(ValueError, match="publish_mode"):
        SupervisedOutputWorker(
            sup,
            {},
            lambda ref: {},
            output_rate_hz=50.0,
            publish_mode="polling",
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
