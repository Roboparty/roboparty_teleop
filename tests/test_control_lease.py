"""Optional control lease (heartbeat) for the control API."""

from __future__ import annotations

import json
import time

import pytest

from roboparty_teleop.contract import TeleopValidationError
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.runtime import ReferenceState, ReferenceSupervisor, SupervisedOutputWorker

zmq = pytest.importorskip("zmq")

from roboparty_teleop.control import ControlServer, TeleopController  # noqa: E402
from roboparty_teleop.control import protocol as P  # noqa: E402
from roboparty_teleop.control.client import ControlClient  # noqa: E402
from test_control_api import (  # noqa: E402
    _Sink,
    _deploy_worker,
    _encoder,
    _reference,
    _supervised_config,
    _wait_until,
)

STAND_Z = 0.78


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _controller(worker, clock, timeout_s: float = 0.5) -> TeleopController:
    return TeleopController(worker, source="pico", lease_timeout_s=timeout_s, monotonic=clock)


def _lease(controller, action: str, token: str) -> dict:
    return controller.handle({"cmd": "lease", "args": {"action": action, "token": token}})


def _grant(controller, token: str | None) -> dict:
    args = {"enabled": True}
    if token is not None:
        args["token"] = token
    return controller.handle({"cmd": "publish", "args": args})


def _follow(controller, supervisor, worker, token: str) -> None:
    def feed():
        supervisor.observe(_reference(int(time.monotonic_ns() // 1000)))

    _wait_until(
        lambda: (feed(), controller.handle({"cmd": "follow", "args": {"token": token}})["ok"])[1]
    )
    _wait_until(lambda: (feed(), worker.mode() == "follow")[1])


def _wait_closed_in_stand(worker, sink) -> None:
    _wait_until(lambda: not worker.publish_enabled and not worker.publish_off_pending)
    assert worker.mode() == "stand"
    assert sink.last()["root_position"][2] == pytest.approx(STAND_Z)
    settled = sink.count()
    time.sleep(0.05)
    assert sink.count() == settled  # the gate closed right after the final stand frame


def test_lease_disabled_by_default_keeps_p3_semantics():
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=False)
    controller = TeleopController(worker, source="pico")
    assert not controller.lease_enabled
    reply = _lease(controller, "acquire", "a")
    assert reply["code"] == P.UNSUPPORTED and reply["result"] == {"enabled": False}
    assert _grant(controller, None)["ok"]
    assert controller.tick_lease() is False
    assert controller.snapshot()["lease"] == {"enabled": False}
    assert worker.publish_enabled


def test_lease_validates_requests():
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=False)
    controller = _controller(worker, _Clock())
    for args in (
        {"action": "grab", "token": "a"},
        {"action": "acquire"},
        {"action": "acquire", "token": ""},
        {"action": "acquire", "token": 7},
        {"action": "acquire", "token": "x" * (P.LEASE_TOKEN_MAX_LEN + 1)},
    ):
        assert controller.handle({"cmd": "lease", "args": args})["code"] == P.BAD_REQUEST
    assert _lease(controller, "renew", "a")["code"] == P.LEASE_REQUIRED
    with pytest.raises(ValueError):
        TeleopController(worker, source="pico", lease_timeout_s=-1.0)


def test_lease_gates_grant_and_follow_then_expiry_restores_and_closes_e():
    clock = _Clock()
    worker, supervisor, sink = _deploy_worker(publish_enabled=False)
    controller = _controller(worker, clock)
    worker.start()
    try:
        # Without a lease nothing can grant E or start following.
        assert _grant(controller, None)["code"] == P.LEASE_REQUIRED
        assert controller.handle({"cmd": "follow"})["code"] == P.LEASE_REQUIRED
        assert sink.count() == 0

        acquired = _lease(controller, "acquire", "rd-1")
        assert acquired["ok"] and acquired["result"]["active"]
        assert acquired["result"]["took_over"] is False
        assert acquired["result"]["timeout_ms"] == pytest.approx(500.0)
        assert _grant(controller, "rd-0")["code"] == P.LEASE_REQUIRED  # wrong token
        assert _grant(controller, "rd-1")["ok"]
        _follow(controller, supervisor, worker, "rd-1")

        # Heartbeats keep the lease alive well past the first deadline.
        for _ in range(3):
            clock.advance(0.4)
            assert _lease(controller, "renew", "rd-1")["ok"]
            assert controller.tick_lease() is False
        assert worker.mode() == "follow"
        controller.drain_events()

        # The holder goes silent: the lease expires and E is withdrawn smoothly.
        clock.advance(0.51)
        assert controller.tick_lease() is True
        _wait_closed_in_stand(worker, sink)
        events = controller.drain_events()
        assert [e["state"] for e in events if e["type"] == "lease"] == ["expired"]
        lease = controller.snapshot()["lease"]
        assert lease["active"] is False and lease["expired_count"] == 1
        assert lease["remaining_ms"] is None

        # The stale token is dead, and a fresh lease does not bring E back.
        assert _lease(controller, "renew", "rd-1")["code"] == P.LEASE_REQUIRED
        assert _grant(controller, "rd-1")["code"] == P.LEASE_REQUIRED
        again = _lease(controller, "acquire", "rd-2")
        assert again["ok"] and again["result"]["publish"] == "off"
        assert not worker.publish_enabled
        follow = controller.handle({"cmd": "follow", "args": {"token": "rd-2"}})
        assert follow["code"] == P.PUBLISH_DISABLED
    finally:
        worker.stop()


def test_lease_exclusive_until_expired_then_new_holder_starts_disarmed():
    clock = _Clock()
    worker, supervisor, sink = _deploy_worker(publish_enabled=False)
    controller = _controller(worker, clock, timeout_s=5.0)
    worker.start()
    try:
        _lease(controller, "acquire", "old")
        assert _grant(controller, "old")["ok"]
        _follow(controller, supervisor, worker, "old")

        # A second instance cannot steal an active lease or withdraw E.
        assert _lease(controller, "acquire", "new")["code"] == P.LEASE_REQUIRED
        assert _lease(controller, "renew", "old")["ok"]
        assert worker.publish_enabled
        clock.advance(5.1)
        assert _lease(controller, "acquire", "new")["ok"]
        _wait_closed_in_stand(worker, sink)
        assert _lease(controller, "renew", "old")["code"] == P.LEASE_REQUIRED
        events = [e for e in controller.drain_events() if e["type"] == "lease"]
        assert [e["state"] for e in events] == ["expired"]
        # The new holder must grant E itself, and following never resumes on its own.
        assert _grant(controller, "new")["ok"]
        time.sleep(0.05)
        assert worker.mode() == "stand"
    finally:
        worker.stop()


def test_lease_release_withdraws_e_and_same_token_acquire_is_a_renewal():
    clock = _Clock()
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=False)
    controller = _controller(worker, clock)
    _lease(controller, "acquire", "t")
    assert _grant(controller, "t")["ok"]
    clock.advance(0.3)
    renewed = _lease(controller, "acquire", "t")
    assert renewed["ok"] and renewed["message"] == "lease renewed"
    assert worker.publish_enabled  # renewing never touches E
    clock.advance(0.3)
    assert controller.tick_lease() is False

    worker._publish_cycle()  # the stand has actually reached the sink
    released = _lease(controller, "release", "t")
    assert released["ok"] and released["result"]["active"] is False
    assert not worker.publish_enabled  # already in stand, so the gate closes at once
    assert _lease(controller, "release", "t")["code"] == P.LEASE_REQUIRED
    # Withdrawing E and restoring never need the lease.
    assert controller.handle({"cmd": "publish", "args": {"enabled": False}})["ok"]
    assert controller.handle({"cmd": "restore"})["ok"]


def test_lease_heartbeats_are_not_recorded_as_commands():
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=False)
    controller = _controller(worker, _Clock())
    controller.handle({"id": "a", "cmd": "lease", "args": {"action": "acquire", "token": "t"}})
    controller.drain_events()
    controller.status_changed()
    controller.handle({"id": "r", "cmd": "lease", "args": {"action": "renew", "token": "t"}})
    assert controller.drain_events() == []
    assert controller.status_changed() is False
    assert controller.snapshot()["last_command"]["id"] == "a"


def test_lease_supervisor_only_expiry_stops_output_immediately():
    clock = _Clock()
    supervisor = ReferenceSupervisor(delayed_after_ms=100, stale_after_ms=400, stale_action="stop")
    worker = SupervisedOutputWorker(
        supervisor, {"rp1_gmr": [_Sink()]}, _encoder, output_rate_hz=200, publish_enabled=False
    )
    controller = _controller(worker, clock)
    _lease(controller, "acquire", "t")
    assert _grant(controller, "t")["ok"]
    clock.advance(1.0)
    assert controller.tick_lease() is True
    assert not worker.publish_enabled and not worker.publish_off_pending
    assert supervisor.health_snapshot().state is ReferenceState.MANUAL_STOP


def test_lease_config_validation_and_runner_wiring(tmp_path):
    assert _supervised_config().control["lease_timeout_ms"] == 0.0
    for bad in (-1, 50, float("nan"), True, "1000"):
        with pytest.raises(TeleopValidationError, match="lease_timeout_ms"):
            _supervised_config(control={"lease_timeout_ms": bad})
    with pytest.raises(TeleopValidationError, match="publish_on_start"):
        _supervised_config(control={"lease_timeout_ms": 1000, "publish_on_start": True})
    runner = UnifiedTeleopRunner(
        _supervised_config(
            control={
                "enabled": True,
                "lease_timeout_ms": 1500,
                "command_endpoint": f"ipc://{tmp_path}/c.sock",
                "status_endpoint": f"ipc://{tmp_path}/s.sock",
            }
        )
    )
    assert runner._control.lease_enabled
    assert runner._control.lease_timeout_s == pytest.approx(1.5)
    assert runner._control.snapshot()["lease"]["enabled"] is True


def test_zmq_lease_expires_without_traffic_and_is_published(tmp_path):
    worker, _supervisor, _sink = _deploy_worker(publish_enabled=False)
    controller = TeleopController(worker, source="pico", lease_timeout_s=0.3)
    cmd = f"ipc://{tmp_path}/cmd.sock"
    pub = f"ipc://{tmp_path}/pub.sock"
    server = ControlServer(controller, command_endpoint=cmd, status_endpoint=pub, status_rate_hz=20)
    context = zmq.Context.instance()
    sub = context.socket(zmq.SUB)
    sub.setsockopt(zmq.SUBSCRIBE, b"")
    sub.setsockopt(zmq.RCVTIMEO, 2000)
    server.start()
    try:
        sub.connect(pub)
        sub.recv_multipart()
        with ControlClient(cmd, timeout_s=2.0) as client:
            assert client.call("lease", {"action": "acquire", "token": "z"})["ok"]
            assert client.call("publish", {"enabled": True, "token": "z"})["ok"]
        worker._publish_cycle()
        granted_at = time.monotonic()
        seen_event = seen_status = False
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not (seen_event and seen_status):
            topic, payload = sub.recv_multipart()
            message = json.loads(payload)
            if topic == P.TOPIC_EVENT and message.get("type") == "lease":
                assert message["state"] == "expired"
                assert time.monotonic() - granted_at >= 0.25
                seen_event = True
            if (
                topic == P.TOPIC_STATUS
                and seen_event
                and message["lease"]["active"] is False
                and message["publish"] == "off"
            ):
                assert message["lease"]["expired_count"] == 1
                seen_status = True
        assert seen_event and seen_status
        assert not worker.publish_enabled
    finally:
        sub.close(0)
        server.stop()
    assert server.error is None
