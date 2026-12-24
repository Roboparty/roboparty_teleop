"""Control/status API, publish permission E, input_lock and recording compat."""

from __future__ import annotations

import json
import threading
import time

import pytest
import yaml

from roboparty_teleop.config import TeleopConfig, load_config
from roboparty_teleop.contract import TeleopValidationError
from roboparty_teleop.deploy import DeployReferencePolicy
from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.runtime import (
    ReferenceState,
    ReferenceSupervisor,
    SupervisedOutputWorker,
)
from roboparty_teleop.sources import SourceFrame

zmq = pytest.importorskip("zmq")

from roboparty_teleop.control import ControlServer, TeleopController  # noqa: E402
from roboparty_teleop.control import protocol as P  # noqa: E402
from roboparty_teleop.control.client import ControlClient  # noqa: E402


IDLE_JOINTS = [0.0] * 28


def _policy(**overrides) -> DeployReferencePolicy:
    values = dict(
        processor="rp1_gmr",
        idle_root_position=(0.0, 0.0, 0.78),
        idle_root_orientation=(1.0, 0.0, 0.0, 0.0),
        idle_joint_position=IDLE_JOINTS,
        transition_steps=2,
        source_timeout_ms=1000.0,
    )
    values.update(overrides)
    return DeployReferencePolicy(**values)


def _live_payload(z: float = 0.9) -> dict:
    return {
        "processor": "rp1_gmr",
        "root_position": [0.1, 0.2, z],
        "root_orientation": [1.0, 0.0, 0.0, 0.0],
        "joint_position": [0.5] * 28,
    }


def _reference(sequence: int) -> RobotReference:
    return RobotReference(
        sequence_id=sequence,
        source_timestamp_ns=sequence * 10,
        processor="rp1_gmr",
        joint_position=[0.5] * 28,
        root_position=[0.1, 0.2, 0.9],
        root_orientation=[1.0, 0.0, 0.0, 0.0],
    )


def _wait_until(predicate, timeout_s: float = 2.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.002)
    assert predicate()


class _Sink:
    def __init__(self) -> None:
        self.payloads: list[dict] = []
        self.lock = threading.Lock()

    def open(self) -> None:
        pass

    def publish(self, payload) -> None:
        with self.lock:
            self.payloads.append(payload)

    def close(self) -> None:
        pass

    def count(self) -> int:
        with self.lock:
            return len(self.payloads)

    def last(self) -> dict:
        with self.lock:
            return self.payloads[-1]


def _encoder(reference: RobotReference) -> dict:
    return {
        "processor": reference.processor,
        "root_position": list(reference.root_position),
        "root_orientation": list(reference.root_orientation),
        "joint_position": list(reference.joint_position),
    }


def _deploy_worker(*, publish_enabled: bool, policy: DeployReferencePolicy | None = None):
    sink = _Sink()
    supervisor = ReferenceSupervisor(delayed_after_ms=100, stale_after_ms=400, stale_action="stop")
    worker = SupervisedOutputWorker(
        supervisor,
        {"rp1_gmr": [sink]},
        _encoder,
        output_rate_hz=200,
        deploy_policy=policy or _policy(),
        publish_enabled=publish_enabled,
    )
    return worker, supervisor, sink


# --------------------------------------------------------------------------
# Deploy policy / supervisor primitives
# --------------------------------------------------------------------------


def test_policy_start_block_refuses_every_start_path():
    policy = _policy()
    policy.tick(_live_payload(), 0.0)
    policy.set_start_block("blocked")
    assert policy.request_start(wait=False) == "blocked"
    policy.observe_buttons(right_primary=False)
    policy.observe_buttons(right_primary=True)
    policy.tick(_live_payload(), 0.0)
    assert policy.mode == "idle"
    assert policy.in_stand

    policy.set_start_block(None)
    assert policy.request_start(wait=False) is None
    assert policy.mode == "transition"


def test_policy_start_block_drops_a_pending_button_start():
    policy = _policy()
    policy.observe_buttons(right_primary=False)
    policy.observe_buttons(right_primary=True)  # no live frame yet -> waits
    assert policy.waiting_for_live
    policy.set_start_block("blocked")
    assert not policy.waiting_for_live
    policy.set_start_block(None)
    policy.tick(_live_payload(), 0.0)
    assert policy.mode == "idle"


def test_policy_masked_press_is_consumed_and_never_fires_after_unlock():
    policy = _policy()
    policy.tick(_live_payload(), 0.0)
    policy.observe_buttons(right_primary=False, allow_start=False)
    policy.observe_buttons(right_primary=True, allow_start=False)
    # Unlock while the button is still held: no new edge, no start.
    policy.observe_buttons(right_primary=True, allow_start=True)
    assert policy.mode == "idle"
    policy.observe_buttons(right_primary=False)
    policy.observe_buttons(right_primary=True)
    assert policy.mode == "transition"


def test_policy_stop_is_never_masked():
    policy = _policy(transition_steps=0)
    policy.tick(_live_payload(), 0.0)
    assert policy.request_start() is None
    assert policy.mode == "live"
    policy.observe_buttons(right_primary=None, left_primary=False, allow_start=False)
    policy.observe_buttons(right_primary=None, left_primary=True, allow_start=False)
    assert policy.mode == "idle"


def test_supervisor_masked_resume_and_api_resume():
    now = [0]
    supervisor = ReferenceSupervisor(
        delayed_after_ms=10, stale_after_ms=20, clock_ns=lambda: now[0]
    )
    supervisor.observe(_reference(1))
    supervisor.force_manual_stop()
    assert supervisor.state is ReferenceState.MANUAL_STOP
    supervisor.observe_buttons(right_primary=False, allow_resume=False)
    supervisor.observe_buttons(right_primary=True, allow_resume=False)
    supervisor.observe(_reference(2))
    assert supervisor.state is ReferenceState.MANUAL_STOP

    assert supervisor.request_resume() is None
    assert supervisor.state is ReferenceState.LIVE

    supervisor.force_manual_stop()
    now[0] = 50_000_000  # 50 ms later: reference is stale
    assert supervisor.request_resume() is not None
    assert supervisor.state is ReferenceState.MANUAL_STOP


# --------------------------------------------------------------------------
# Publish permission E and input_lock on the output worker
# --------------------------------------------------------------------------


def test_worker_publishes_nothing_until_e_and_then_starts_from_stand():
    worker, supervisor, sink = _deploy_worker(publish_enabled=False)
    worker.start()
    try:
        supervisor.observe(_reference(1))
        time.sleep(0.05)
        assert sink.count() == 0
        assert worker.request_follow() is not None
        assert worker.mode() == "stand"
        # Local A is refused while E is off.
        worker.observe_buttons(right_primary=False, right_secondary=None)
        worker.observe_buttons(right_primary=True, right_secondary=None)
        assert worker.mode() == "stand"

        assert worker.set_publish_enabled(True) == "on"
        _wait_until(lambda: sink.count() > 0)
        assert sink.payloads[0]["root_position"][2] == pytest.approx(0.78)
    finally:
        worker.stop()


def test_worker_e_off_while_following_restores_then_closes_gate():
    worker, supervisor, sink = _deploy_worker(publish_enabled=True)
    worker.start()
    try:
        def feed():
            supervisor.observe(_reference(int(time.monotonic_ns() // 1000)))

        feed()
        _wait_until(lambda: sink.count() > 0)
        _wait_until(lambda: (feed(), worker.request_follow() is None)[1])
        _wait_until(lambda: (feed(), worker.mode() == "follow")[1])

        assert worker.set_publish_enabled(False) == "off_pending"
        assert worker.request_follow() == worker_module_publish_disabled()
        _wait_until(lambda: not worker.publish_enabled)
        assert not worker.publish_off_pending
        assert worker.mode() == "stand"
        # The last published frame is the stand, not a live frame.
        assert sink.last()["root_position"][2] == pytest.approx(0.78)
        settled = sink.count()
        time.sleep(0.05)
        assert sink.count() == settled
    finally:
        worker.stop()


def worker_module_publish_disabled() -> str:
    from roboparty_teleop.runtime.supervisor_worker import PUBLISH_DISABLED

    return PUBLISH_DISABLED


def test_input_lock_masks_local_follow_but_not_api_or_stop():
    worker, supervisor, sink = _deploy_worker(publish_enabled=True)
    policy = worker.deploy_policy
    policy.tick(_live_payload(), 0.0)
    worker.set_input_lock(True)
    worker.observe_buttons(right_primary=False, right_secondary=None)
    worker.observe_buttons(right_primary=True, right_secondary=None)
    assert policy.mode == "idle"
    # The control API still works while local input is locked.
    assert worker.request_follow() is None
    assert policy.mode == "transition"
    # Stop (left X) passes through the lock.
    worker.observe_buttons(right_primary=None, right_secondary=None, left_primary=False)
    worker.observe_buttons(right_primary=None, right_secondary=None, left_primary=True)
    assert policy.live_requested is False


def test_without_control_api_worker_keeps_always_publish_default():
    sink = _Sink()
    worker = SupervisedOutputWorker(
        ReferenceSupervisor(), {"rp1_gmr": [sink]}, _encoder, output_rate_hz=100
    )
    assert worker.publish_enabled is True


def test_supervisor_only_e_on_requires_explicit_follow():
    sink = _Sink()
    supervisor = ReferenceSupervisor(delayed_after_ms=100, stale_after_ms=400, stale_action="stop")
    worker = SupervisedOutputWorker(
        supervisor, {"rp1_gmr": [sink]}, _encoder, output_rate_hz=200, publish_enabled=False
    )
    worker.start()
    try:
        supervisor.observe(_reference(1))
        time.sleep(0.03)
        assert sink.count() == 0
        assert worker.set_publish_enabled(True) == "on"
        time.sleep(0.03)
        assert sink.count() == 0  # MANUAL_STOP until follow
        assert worker.in_stand()
        supervisor.observe(_reference(2))
        assert worker.request_follow() is None
        _wait_until(lambda: sink.count() > 0)
        assert worker.mode() == "follow"
        assert not worker.in_stand()
    finally:
        worker.stop()


# --------------------------------------------------------------------------
# Controller (transport independent)
# --------------------------------------------------------------------------


class _FakePN:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.generation = 0

    def send(self, key: str) -> bool:
        self.keys.append(key)
        self.generation += 1
        return True


def test_controller_pn_requires_stand_and_pn_source():
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=True)
    no_pn = TeleopController(worker, source="pico")
    reply = no_pn.handle({"id": "1", "cmd": "pn", "args": {"action": "calibrate"}})
    assert reply["code"] == P.UNSUPPORTED and reply["id"] == "1"

    pn = _FakePN()
    controller = TeleopController(
        worker, source="pnlink", pn_command=pn.send, pn_generation=lambda: pn.generation
    )
    ok = controller.handle({"id": "2", "cmd": "pn", "args": {"action": "calibrate"}})
    assert ok["ok"] and ok["result"]["generation"] == 1 and pn.keys == ["c"]

    worker.deploy_policy.tick(_live_payload(), 0.0)
    assert worker.request_follow() is None
    refused = controller.handle({"id": "3", "cmd": "pn", "args": {"action": "zero_position"}})
    assert refused["code"] == P.NOT_IN_STAND
    assert pn.keys == ["c"]

    bad = controller.handle({"id": "4", "cmd": "pn", "args": {"action": "explode"}})
    assert bad["code"] == P.BAD_REQUEST


def test_controller_validates_requests_and_reports_codes():
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=False)
    controller = TeleopController(worker, source="pico", build={"commit": "abc"})
    assert controller.handle([1, 2])["code"] == P.BAD_REQUEST
    assert controller.handle({"id": 1, "cmd": "nope"})["code"] == P.UNKNOWN_COMMAND
    assert controller.handle({"v": 9, "cmd": "ping"})["code"] == P.BAD_REQUEST
    assert controller.handle({"cmd": "publish", "args": {"enabled": "yes"}})["code"] == P.BAD_REQUEST
    assert controller.handle({"cmd": "follow"})["code"] == P.PUBLISH_DISABLED
    assert controller.handle({"cmd": "publish", "args": {"enabled": True}})["ok"]
    assert controller.handle({"cmd": "follow"})["code"] == P.NO_FRESH_FRAME
    assert controller.handle({"cmd": "restore"})["ok"]
    status = controller.handle({"cmd": "status"})["result"]
    assert status["schema"] == P.STATUS_SCHEMA
    assert status["publish"] == "on" and status["mode"] == "stand"
    assert status["last_command"]["cmd"] == "restore"
    assert status["build"] == {"commit": "abc"}


def test_controller_emits_raw_button_edges_even_when_locked():
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=True)
    worker.set_input_lock(True)
    controller = TeleopController(worker, source="pico")
    frame = lambda **buttons: SourceFrame(  # noqa: E731
        timestamp_ns=1,
        controllers={"right": {"secondary_button": buttons.get("b", False)},
                     "left": {"secondary_button": buttons.get("y", False)}},
    )
    controller.observe_source_frame(frame())
    assert controller.drain_events() == []  # initial released state is not an edge
    controller.observe_source_frame(frame(b=True))
    controller.observe_source_frame(frame(b=True))
    controller.observe_source_frame(frame(b=False, y=True))
    events = [(e["side"], e["button"], e["pressed"]) for e in controller.drain_events()]
    # Within one frame sides are reported left before right.
    assert events == [
        ("right", "secondary", True),
        ("left", "secondary", True),
        ("right", "secondary", False),
    ]


# --------------------------------------------------------------------------
# ZMQ server end to end
# --------------------------------------------------------------------------


def test_zmq_server_round_trip_status_and_events(tmp_path):
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=False)
    controller = TeleopController(worker, source="pico")
    cmd = f"ipc://{tmp_path}/cmd.sock"
    pub = f"ipc://{tmp_path}/pub.sock"
    server = ControlServer(controller, command_endpoint=cmd, status_endpoint=pub, status_rate_hz=50)
    context = zmq.Context.instance()
    sub = context.socket(zmq.SUB)
    sub.setsockopt(zmq.SUBSCRIBE, b"")
    sub.setsockopt(zmq.RCVTIMEO, 2000)
    server.start()
    try:
        sub.connect(pub)
        topic, payload = sub.recv_multipart()  # heartbeat arrives without commands
        assert topic in {P.TOPIC_STATUS, P.TOPIC_EVENT}

        with ControlClient(cmd, timeout_s=2.0) as client:
            assert client.call("ping")["ok"]
            reply = client.call("publish", {"enabled": True}, request_id="req-7")
            assert reply == {
                "v": 1, "id": "req-7", "ok": True, "code": "ok",
                "message": "publish on", "result": {"publish": "on"},
            }
            assert client.call("input_lock", {"locked": True})["result"] == {"input_lock": True}

        seen_event = seen_status = False
        seqs = []
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not (seen_event and seen_status):
            topic, payload = sub.recv_multipart()
            message = json.loads(payload)
            seqs.append(message["seq"])
            if topic == P.TOPIC_EVENT and message.get("cmd") == "publish":
                assert message["id"] == "req-7" and message["code"] == "ok"
                seen_event = True
            if topic == P.TOPIC_STATUS and message["input_lock"]:
                assert message["publish"] == "on"
                assert message["boot_id"] == controller.boot_id
                seen_status = True
        assert seen_event and seen_status
        assert seqs == sorted(seqs)

        raw = context.socket(zmq.REQ)
        raw.setsockopt(zmq.RCVTIMEO, 2000)
        raw.setsockopt(zmq.LINGER, 0)
        raw.connect(cmd)
        raw.send(b"not json")
        assert json.loads(raw.recv())["code"] == P.BAD_REQUEST
        raw.close(0)
    finally:
        sub.close(0)
        server.stop()
    assert server.error is None


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------


def _supervised_config(**extra) -> TeleopConfig:
    return TeleopConfig(
        components=("body", "controllers"),
        processors=("rp1_gmr",),
        processor_options={
            "rp1_gmr": {"robot_xml": "/tmp/rp1.xml", "ik_config": "/tmp/xrobot_to_rp1.json"}
        },
        outputs=({"type": "zmq", "processor": "rp1_gmr", "endpoint": "tcp://127.0.0.1:28799"},),
        command_gate="always",
        supervision={
            "enabled": True,
            "output_rate_hz": 50,
            "delayed_after_ms": 100,
            "stale_after_ms": 200,
            "stale_action": "stop",
        },
        **extra,
    )


def test_control_defaults_and_validation():
    config = _supervised_config()
    assert config.control["enabled"] is False
    assert config.control["publish_on_start"] is False
    with pytest.raises(TeleopValidationError, match="unsupported control options"):
        _supervised_config(control={"enabled": True, "port": 1})
    with pytest.raises(TeleopValidationError, match="must differ"):
        _supervised_config(control={"command_endpoint": "tcp://127.0.0.1:1",
                                    "status_endpoint": "tcp://127.0.0.1:1"})
    with pytest.raises(TeleopValidationError, match="endpoint"):
        _supervised_config(control={"command_endpoint": "127.0.0.1:1"})
    with pytest.raises(TeleopValidationError, match="requires runtime.supervision"):
        TeleopConfig(
            components=("body",),
            processors=("rp1_gmr",),
            processor_options={"rp1_gmr": {"robot_xml": "/tmp/a.xml", "ik_config": "/tmp/a.json"}},
            outputs=({"type": "zmq", "processor": "rp1_gmr", "endpoint": "tcp://127.0.0.1:28799"},),
            control={"enabled": True},
        )


def test_runner_with_control_starts_with_e_off_and_feeds_events(tmp_path):
    runner = UnifiedTeleopRunner(
        _supervised_config(
            control={
                "enabled": True,
                "command_endpoint": f"ipc://{tmp_path}/c.sock",
                "status_endpoint": f"ipc://{tmp_path}/s.sock",
            }
        )
    )
    assert runner._control_server is not None
    assert runner._supervisor_worker.publish_enabled is False
    assert runner._control.build.get("config_sha256")
    runner._observe_source_sample(
        SourceFrame(timestamp_ns=1, controllers={"right": {"secondary_button": True}})
    )
    assert runner._control.drain_events()[0]["button"] == "secondary"

    plain = UnifiedTeleopRunner(_supervised_config())
    assert plain._control_server is None
    assert plain._supervisor_worker.publish_enabled is True


@pytest.fixture(autouse=True)
def _zmq_config_env(monkeypatch):
    for name, value in {
        "RP1_ZMQ_ENDPOINT": "tcp://127.0.0.1:28799",
        "RP1_ROBOT_XML": "/tmp/rp1_24dof.xml",
        "RP1_GMR_IK_CONFIG": "/tmp/xrobot_to_rp1_24dof.json",
        "XR_SOURCE_MODE": "polling",
    }.items():
        monkeypatch.setenv(name, value)


def _write_with_recording(tmp_path, recording) -> str:
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "configs" / "teleop_zmq.yaml"
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    data["recording"] = recording
    target = tmp_path / "with_recording.yaml"
    target.write_text(yaml.safe_dump(data), encoding="utf-8")
    return str(target)


@pytest.mark.parametrize("recording", [None, {}, {"enabled": False, "task": "x"}])
def test_disabled_legacy_recording_block_is_accepted(tmp_path, recording):
    baseline = load_config(_write_with_recording(tmp_path, {"enabled": False}))
    config = load_config(_write_with_recording(tmp_path, recording))
    assert not hasattr(config, "recording")
    assert config.outputs == baseline.outputs


def test_enabled_legacy_recording_block_is_rejected_with_migration_hint(tmp_path):
    with pytest.raises(TeleopValidationError, match="recording moved to robodata"):
        load_config(_write_with_recording(tmp_path, {"enabled": True}))
    with pytest.raises(TeleopValidationError, match="recording.enabled"):
        load_config(_write_with_recording(tmp_path, {"enabled": "yes"}))


def test_regrant_during_return_unblocks_service_and_api_without_auto_start():
    worker, _, _ = _deploy_worker(publish_enabled=True)
    policy = worker.deploy_policy
    policy.tick(_live_payload(), 0.0)
    assert worker.request_follow() is None
    for _ in range(2):
        policy.tick(_live_payload(), 0.0)
        assert worker.request_follow() is None  # a retry must not restart the blend
    assert worker.mode() == "follow"
    assert worker.set_publish_enabled(False) == "off_pending"
    policy.tick(_live_payload(), 0.0)
    assert worker.set_publish_enabled(False) == "off_pending"
    worker.request_restore()
    assert policy.request_start() == worker_module_publish_disabled()
    assert worker.set_publish_enabled(True) == "on"
    policy.tick(_live_payload(), 0.0)
    assert worker.mode() == "stand"
    assert policy.request_start() is None  # direct ROS service path
    assert worker.request_follow() is None


@pytest.mark.parametrize("restore_first", [False, True])
def test_zero_step_return_publishes_final_stand_before_closing(restore_first):
    worker, supervisor, sink = _deploy_worker(
        publish_enabled=True, policy=_policy(transition_steps=0)
    )
    supervisor.observe(_reference(1))
    worker.start()
    try:
        _wait_until(lambda: worker.request_follow() is None)
        _wait_until(lambda: sink.last()["joint_position"] == [0.5] * 28)
        if restore_first:
            worker.request_restore()
        worker.set_publish_enabled(False)
        _wait_until(lambda: not worker.publish_enabled)
        assert worker.in_stand()
        assert sink.last()["joint_position"] == IDLE_JOINTS
    finally:
        worker.stop()


@pytest.mark.parametrize("deploy", [False, True])
def test_local_stop_wins_over_simultaneous_a_and_api_follow(deploy):
    worker, supervisor, _ = _deploy_worker(publish_enabled=True)
    if not deploy:
        worker.deploy_policy = None
    else:
        worker.deploy_policy.tick(_live_payload(), 0.0)
    supervisor.observe(_reference(1))
    controller = TeleopController(worker, source="pico")
    worker.observe_buttons(right_secondary=False, left_primary=True, right_primary=True)
    assert worker.in_stand()
    assert controller.handle({"cmd": "follow"})["code"] == P.STOP_HELD
    worker.observe_buttons(right_secondary=False, left_primary=False, right_primary=True)
    assert worker.in_stand()  # no deferred A edge
    assert controller.handle({"cmd": "follow"})["ok"]


@pytest.mark.parametrize("deploy", [False, True])
def test_lock_cancels_local_start_waiting_for_a_frame(deploy):
    worker, supervisor, _ = _deploy_worker(publish_enabled=True)
    if not deploy:
        worker.deploy_policy = None
        worker.request_restore()
    worker.observe_buttons(right_secondary=False, right_primary=False)
    worker.observe_buttons(right_secondary=False, right_primary=True)
    worker.set_input_lock(True)
    worker.set_input_lock(False)
    supervisor.observe(_reference(1))
    if deploy:
        worker.deploy_policy.tick(_live_payload(), 0.0)
    assert worker.in_stand()
    assert worker.request_follow() is None


def test_supervisor_only_startup_gate_and_missing_pad_keyboard_stop():
    runner = UnifiedTeleopRunner(_supervised_config(control={"enabled": True}))
    runner._supervisor_worker.observe(_reference(1))
    state = runner._control.snapshot()
    assert state["reference"]["state"] == "live"
    assert state["mode"] == "stopped" and state["in_stand"] and state["publish"] == "off"

    runner = UnifiedTeleopRunner(
        _supervised_config(control={"enabled": True, "publish_on_start": True})
    )
    worker = runner._supervisor_worker
    assert worker.publish_enabled and worker.supervisor.state is ReferenceState.MANUAL_STOP
    assert runner._control.handle({"cmd": "follow"})["code"] == P.NO_FRESH_FRAME
    worker.observe(_reference(2))
    assert worker.supervisor.tick() is None
    assert worker.request_follow() is None
    runner._keyboard.handle_key("x")
    assert worker.mode() == "stopped"
    assert worker.request_follow() is None  # keyboard release with no pad sample
    runner._observe_supervisor_buttons(SourceFrame(
        timestamp_ns=3, controllers={"left": {"primary_button": True}},
    ))
    runner._observe_supervisor_buttons(SourceFrame(timestamp_ns=4))
    runner._keyboard.handle_key("x")
    assert runner._control.handle({"cmd": "follow"})["code"] == P.STOP_HELD


def test_supervisor_follow_without_any_reference_does_not_arm():
    supervisor = ReferenceSupervisor()
    assert supervisor.request_resume() is not None


def test_control_auto_capture_and_no_pico_stop_delegation(tmp_path):
    from pathlib import Path

    base = Path(__file__).resolve().parents[1] / "configs/rp1_deploy/teleop_ros2_28dof.yaml"
    data = yaml.safe_load(base.read_text(encoding="utf-8"))
    data["input"].pop("capture")
    data["pico_topics"] = data["visualization"] = {"enabled": False}
    data["control"] = {"enabled": True}
    path = tmp_path / "pico.yaml"
    path.write_text(yaml.safe_dump(data))
    plan = load_config(path).acquisition_plan
    for name in ("primary", "secondary", "axis_click"):
        assert plan.enabled("controllers", name)
    data["runtime"]["controller_stop"] = False
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(TeleopValidationError, match="controller_stop"):
        load_config(path)


def test_inproc_server_rejects_multipart_without_executing_or_losing_rep_socket():
    worker, _, _ = _deploy_worker(publish_enabled=False)
    controller = TeleopController(worker, source="pico")
    endpoint = f"inproc://{controller.boot_id}"
    server = ControlServer(controller, command_endpoint=endpoint, status_endpoint=endpoint + "-pub")
    server.start()
    try:
        with zmq.Context.instance().socket(zmq.REQ) as req:
            req.setsockopt(zmq.RCVTIMEO, 1500)
            req.setsockopt(zmq.LINGER, 0)
            req.connect(endpoint)
            req.send_multipart([b'{"cmd":"publish","args":{"enabled":true}}', b'extra'])
            assert req.recv_json()["code"] == P.BAD_REQUEST
            for request in ({"cmd": "restore", "args": []}, {"cmd": "pn", "args": {"action": []}}):
                req.send_json(request)
                assert req.recv_json()["code"] == P.BAD_REQUEST
        with ControlClient(endpoint) as client:
            assert client.call("status")["result"]["publish"] == "off"
    finally:
        server.stop()
    assert server.error is None


def test_pn_dispatch_guards_all_starts_but_does_not_block_stand_output():
    worker, supervisor, sink = _deploy_worker(publish_enabled=True)
    entered, release = threading.Event(), threading.Event()

    def send(key):
        entered.set()
        assert release.wait(2)
        raise RuntimeError("SDK unavailable")

    controller = TeleopController(worker, source="pnlink", pn_command=send)
    replies = []
    thread = threading.Thread(target=lambda: replies.append(
        controller.handle({"cmd": "pn", "args": {"action": "calibrate"}})
    ))
    supervisor.observe(_reference(1))
    worker.start()
    try:
        thread.start()
        assert entered.wait(1)
        count = sink.count()
        _wait_until(lambda: sink.count() > count, timeout_s=1)
        assert worker.deploy_policy.request_start() is not None
        assert controller.handle({"cmd": "follow"})["code"] == P.PN_BUSY
        worker.observe_buttons(right_primary=True, right_secondary=False)
        assert worker.in_stand()
        release.set()
        thread.join(1)
        assert replies[0]["code"] == P.INTERNAL_ERROR
        assert worker.request_follow() is None
    finally:
        release.set()
        thread.join(1)
        worker.stop()


def test_zmq_reference_stream_and_control_gate_together(tmp_path):
    from dataclasses import replace

    command = f"ipc://{tmp_path}/c"
    stream = f"ipc://{tmp_path}/r"
    config = _supervised_config(control={
        "enabled": True, "command_endpoint": command, "status_endpoint": f"ipc://{tmp_path}/s",
    })
    runner = UnifiedTeleopRunner(replace(config, outputs=({
        "type": "zmq", "processor": "rp1_gmr", "endpoint": stream, "bind": True,
    },)))
    worker = runner._supervisor_worker
    worker.start()
    try:
        runner._control_server.start()
        with zmq.Context.instance().socket(zmq.SUB) as sub, ControlClient(command) as client:
            sub.setsockopt(zmq.SUBSCRIBE, b"")
            sub.connect(stream)
            worker.observe(_reference(1))
            assert client.call("follow")["code"] == P.PUBLISH_DISABLED
            assert not sub.poll(60)
            assert client.call("publish", {"enabled": True})["ok"]
            assert not sub.poll(60)
            worker.observe(_reference(2))
            assert client.call("follow")["ok"]
            assert sub.poll(1000) and sub.recv_json()["sequence_id"] == 2
            assert client.call("publish", {"enabled": False})["result"]["publish"] == "off"
            worker.observe(_reference(3))
            # Frames queued before the REP acknowledgement may still arrive.
            while sub.poll(60):
                assert sub.recv_json()["sequence_id"] == 2
    finally:
        runner._control_server.stop()
        worker.stop()
