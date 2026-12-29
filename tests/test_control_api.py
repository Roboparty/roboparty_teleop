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
    supervisor.observe(_reference(1))
    worker.set_input_lock(True)
    worker.observe_buttons(right_primary=False, right_secondary=None)
    worker.observe_buttons(right_primary=True, right_secondary=None)
    assert policy.mode == "idle"
    # The control API still works while local input is locked.
    assert worker.request_follow() is None
    assert supervisor.decide().released
    # Stop (left X) passes through the lock.
    worker.observe_buttons(right_primary=None, right_secondary=None, left_primary=False)
    worker.observe_buttons(right_primary=None, right_secondary=None, left_primary=True)
    assert not supervisor.decide().released


def test_source_follow_gate_blocks_api_and_local_follow():
    # PN-Link withholds poses while capture is stopped or a command such as
    # calibration runs. The control API must not bypass that gate.
    from roboparty_teleop.runtime.supervisor_worker import PN_BUSY

    worker, supervisor, _sink = _deploy_worker(publish_enabled=True)
    controller = TeleopController(worker, source="pnlink")
    allowed = False
    worker.follow_allowed = lambda: allowed
    supervisor.observe(_reference(1))

    refused = controller.handle({"id": "f1", "cmd": "follow"})
    assert refused["ok"] is False and refused["code"] == P.PN_BUSY
    assert refused["message"] == PN_BUSY
    assert worker.request_start() == PN_BUSY
    assert not supervisor.decide().released
    assert worker.mode() == "stand"
    assert controller.snapshot()["last_command"]["code"] == P.PN_BUSY

    allowed = True
    assert controller.handle({"id": "f2", "cmd": "follow"})["ok"]
    assert supervisor.decide().released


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
        assert worker.control_snapshot().in_stand
        supervisor.observe(_reference(2))
        assert worker.request_follow() is None
        _wait_until(lambda: sink.count() > 0)
        assert worker.mode() == "follow"
        assert not worker.control_snapshot().in_stand
    finally:
        worker.stop()


# --------------------------------------------------------------------------
# Controller (transport independent)
# --------------------------------------------------------------------------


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


@pytest.mark.parametrize("lease_timeout_s", [0.0, 5.0], ids=["no_lease", "lease"])
def test_controller_refuses_publish_grant_while_returning_to_stand(lease_timeout_s):
    worker, supervisor, sink = _deploy_worker(
        publish_enabled=False, policy=_policy(transition_steps=5)
    )
    controller = TeleopController(
        worker, source="pico", lease_timeout_s=lease_timeout_s, monotonic=lambda: 1000.0
    )
    token = {"token": "rd"} if lease_timeout_s else {}
    if token:
        assert controller.handle({"cmd": "lease", "args": {"action": "acquire", **token}})["ok"]
    grant = {"id": "grant", "cmd": "publish", "args": {"enabled": True, **token}}

    def cycle_until(predicate) -> None:
        # The worker thread is not started, so the blend only advances here.
        for _ in range(50):
            if predicate():
                return
            supervisor.observe(_reference(time.monotonic_ns() // 1000))
            worker._publish_cycle()
        assert predicate()

    assert controller.handle(grant)["ok"]
    cycle_until(lambda: sink.count() > 0)
    assert controller.handle({"cmd": "follow", "args": token})["ok"]
    cycle_until(lambda: worker.mode() == "follow")
    withdrawn = controller.handle({"cmd": "publish", "args": {"enabled": False}})
    assert withdrawn["ok"] and withdrawn["result"] == {"publish": "off_pending"}

    refused = controller.handle(grant)
    assert refused["ok"] is False
    assert refused["code"] == "not_in_stand"
    assert refused["message"] == "returning to stand"
    assert refused["result"] == {"publish": "off_pending"}
    status = controller.snapshot()
    assert status["publish"] == "off_pending"
    assert status["last_command"]["code"] == "not_in_stand"

    # The refused grant must not cancel the withdrawal.
    cycle_until(lambda: not worker.publish_enabled)
    assert not worker.publish_off_pending
    assert worker.mode() == "stand"
    assert sink.last()["root_position"][2] == pytest.approx(0.78)

    granted = controller.handle(grant)
    assert granted["ok"] and granted["result"] == {"publish": "on"}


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
    with pytest.raises(TeleopValidationError, match="requires supervised outputs"):
        TeleopConfig(
            components=("body",),
            processors=("rp1_gmr",),
            processor_options={"rp1_gmr": {"robot_xml": "/tmp/a.xml", "ik_config": "/tmp/a.json"}},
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
        assert worker.control_snapshot().in_stand
        assert sink.last()["joint_position"] == IDLE_JOINTS
    finally:
        worker.stop()


@pytest.mark.parametrize("deploy", [False, True])
def test_local_stop_wins_over_simultaneous_a_and_api_follow(deploy):
    worker, supervisor, _ = _deploy_worker(publish_enabled=True)
    if not deploy:
        worker.deploy_policy = None
    else:
        worker._publish_cycle()
    supervisor.observe(_reference(1))
    controller = TeleopController(worker, source="pico")
    worker.observe_buttons(right_secondary=False, left_primary=True, right_primary=True)
    assert worker.control_snapshot().in_stand
    assert controller.handle({"cmd": "follow"})["code"] == P.STOP_HELD
    worker.observe_buttons(right_secondary=False, left_primary=False, right_primary=True)
    assert worker.control_snapshot().in_stand  # no deferred A edge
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
        worker._publish_cycle()
    assert worker.control_snapshot().in_stand
    assert worker.request_follow() is None


def test_supervisor_only_startup_gate_and_missing_pad_keyboard_stop():
    runner = UnifiedTeleopRunner(_supervised_config(control={"enabled": True}))
    runner._supervisor_worker.observe(_reference(1))
    state = runner._control.snapshot()
    assert state["reference"]["state"] == "wait_start"
    assert state["reference"]["fresh"]
    assert state["mode"] == "stopped" and state["in_stand"] and state["publish"] == "off"

    runner = UnifiedTeleopRunner(
        _supervised_config(control={"enabled": True, "publish_on_start": True})
    )
    worker = runner._supervisor_worker
    assert worker.publish_enabled and worker.supervisor.state is ReferenceState.STARTING
    assert runner._control.handle({"cmd": "follow"})["code"] == P.NO_FRESH_FRAME
    worker.observe(_reference(2))
    assert worker.supervisor.tick() is None
    assert worker.request_follow() is None
    runner._keyboard.handle_key("x")
    assert worker.mode() == "stopped"
    assert worker.request_follow() is None  # keyboard release with no pad sample
    runner._observe_pad_buttons(SourceFrame(
        timestamp_ns=3, controllers={"left": {"primary_button": True}},
    ))
    runner._keyboard.handle_key("x")
    assert runner._control.handle({"cmd": "follow"})["code"] == P.STOP_HELD
    runner._observe_pad_buttons(SourceFrame(timestamp_ns=4))
    assert runner._control.handle({"cmd": "follow"})["ok"]  # lost pad cannot latch a stop forever


def test_supervisor_follow_without_any_reference_does_not_arm():
    supervisor = ReferenceSupervisor()
    assert supervisor.request_start() is not None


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
            for request in ({"cmd": "restore", "args": []}, {"cmd": []}):
                req.send_json(request)
                assert req.recv_json()["code"] == P.BAD_REQUEST
        with ControlClient(endpoint) as client:
            assert client.call("status")["result"]["publish"] == "off"
    finally:
        server.stop()
    assert server.error is None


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


def test_managed_start_is_exclusive_but_stop_is_not(monkeypatch):
    monkeypatch.setenv("RP_TELEOP_LAUNCH_ID", "this-run")
    runner = UnifiedTeleopRunner(_supervised_config(control={"enabled": True, "lease_timeout_ms": 1500}))
    control, worker = runner._control, runner._supervisor_worker
    info = control.handle({"cmd": "status"})["result"]
    assert info["launch_id"] == "this-run" and info["input_lock"]
    acquire = {"cmd": "lease", "args": {"action": "acquire", "token": "owner"}}
    assert control.handle(acquire)["code"] == P.BAD_REQUEST
    assert control.handle({**acquire, "boot_id": "old"})["code"] == P.BAD_REQUEST
    assert control.handle({**acquire, "boot_id": info["boot_id"]})["ok"]

    def request(cmd, **args):
        return control.handle({"cmd": cmd, "boot_id": info["boot_id"], "args": args})

    assert request("publish", enabled=True, token="owner")["ok"]
    worker.observe(_reference(1))
    assert request("input_lock", locked=False, token="other")["code"] == P.LEASE_REQUIRED
    assert runner._service_start() is not None
    assert request("input_lock", locked=False, token="owner")["ok"]
    assert runner._service_start() is not None
    runner._keyboard.handle_key("a")
    for i, pressed in enumerate((True, False, True)):
        runner._observe_pad_buttons(SourceFrame(
            timestamp_ns=i + 1, controllers={"right": {"primary_button": pressed}},
        ))
    edges = [e["pressed"] for e in control.drain_events() if e["type"] == "button"]
    assert edges == [False, True] and not worker.supervisor.released
    assert request("follow", token="owner")["ok"]
    runner._request_stop()
    assert not worker.supervisor.released
    assert request("follow", token="owner")["ok"]
    runner._observe_pad_buttons(SourceFrame(timestamp_ns=4, controllers={"left": {"primary_button": True}}))
    assert request("follow", token="owner")["code"] == P.STOP_HELD
    assert control.handle({"cmd": "restore"})["ok"]
