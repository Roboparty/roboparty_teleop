"""PN-Link capture/calibration keys: source state machine and runner wiring."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from roboparty_teleop.config import load_config
from roboparty_teleop.contract import TeleopValidationError
from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.sources import pnlink

CONFIGS = Path(__file__).resolve().parents[1] / "configs"
SHIPPED = ["teleop_ros2_pnlink_28dof.yaml", "teleop_modular_pnlink_body_hands.yaml"]


class FakeSDK:
    """Records queued commands and feeds replies/avatars back through poll()."""

    def __init__(self):
        self.now = 100.0
        self.queued, self.events, self.destroyed = [], [], []
        self.code, self.message = 0, ""
        self.queue_error = None
        self.pose = (1, "T-Pose", 3)
        self.app = SimpleNamespace(
            queue_command=self._queue, poll_next_event=self._drain, close=lambda: None
        )
        progress = SimpleNamespace(
            get_step_current_pose=lambda: self.pose[:2],
            get_countdown_current_pose=lambda: (self.pose[2], self.pose[1]),
            get_progress_current_pose=lambda: (self.pose[2], self.pose[1]),
        )
        self.api = SimpleNamespace(
            MCPEventType=SimpleNamespace(AvatarUpdated=1, CommandReply=2),
            MCPReplay=SimpleNamespace(
                MCPReplay_Response=0, MCPReplay_Running=1, MCPReplay_Result=2
            ),
            MCPCalibrateMotionProgressStep=SimpleNamespace(
                CalibrateMotionProgressStep_Prepare=0,
                CalibrateMotionProgressStep_Countdown=1,
                CalibrateMotionProgressStep_Progress=2,
            ),
            MCPCalibrateMotionProgress=lambda _: progress,
            EMCPCommand=SimpleNamespace(**{n: n for n in pnlink.PN_KEY_COMMANDS.values()}),
            MCPCommand=lambda: SimpleNamespace(
                get_result_code=lambda _: self.code,
                get_result_message=lambda _: self.message,
                get_progress=lambda _: 0,
                destroy_command=self.destroyed.append,
            ),
        )

    def _queue(self, command):
        if self.queue_error:
            raise RuntimeError(self.queue_error)
        self.queued.append(command)

    def _drain(self):
        events, self.events = self.events, []
        return events

    def avatar(self):
        self.events.append(
            SimpleNamespace(event_type=1, event_data=SimpleNamespace(avatar_handle=1))
        )

    def reply(self, replay=2, code=0, message=""):
        self.code, self.message = code, message
        self.events.append(
            SimpleNamespace(
                event_type=2,
                event_data=SimpleNamespace(
                    commandRespond=SimpleNamespace(_commandHandle=7, _replay=replay)
                ),
            )
        )


@pytest.fixture
def sdk(monkeypatch):
    fake = FakeSDK()
    monkeypatch.setattr(
        pnlink,
        "time",
        SimpleNamespace(
            monotonic=lambda: fake.now,
            monotonic_ns=lambda: int(fake.now * 1e9),
            time_ns=lambda: int(fake.now * 1e9),
        ),
    )
    identity = {name: ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 0.0)) for name in pnlink.PN_BODY_JOINT_NAMES}
    monkeypatch.setattr(pnlink, "_extract_avatar_joints", lambda *_: [])
    monkeypatch.setattr(pnlink, "pn_local_to_world_fk", lambda *_, **__: identity)
    return fake


def attach(source, sdk):
    source._api, source._app, source._started = sdk.api, sdk.app, True
    return source


@pytest.fixture
def source(sdk):
    return attach(pnlink.PNLinkPollingSource(provider="sdk"), sdk)


def capture(source, sdk):
    sdk.avatar()
    assert source.poll() is not None


@pytest.mark.parametrize("auto_start", [True, False])
def test_start_requests_capture_only_when_configured(monkeypatch, sdk, auto_start):
    for name in ("set_bvh_data", "set_bvh_transformation", "set_bvh_rotation"):
        sdk.api.__dict__.setdefault("_settings", {})[name] = lambda *_: None
    settings = SimpleNamespace(
        **sdk.api._settings, SetSettingsUDPEx=lambda *_: None, SetSettingsUDPServer=lambda *_: None
    )
    sdk.app.set_settings = lambda _: None
    sdk.app.open = lambda: (True, None)
    sdk.api.MCPApplication, sdk.api.MCPSettings = lambda: sdk.app, lambda: settings
    sdk.api.MCPBvhData = SimpleNamespace(Binary=0)
    sdk.api.MCPBvhDisplacement = SimpleNamespace(Enable=0)
    sdk.api.MCPBvhRotation = SimpleNamespace(YXZ=0)
    monkeypatch.setattr(pnlink, "preflight_pn_network", lambda network: network)
    monkeypatch.setattr(pnlink, "load_pn_sdk", lambda _: (sdk.api, None))
    source = pnlink.PNLinkPollingSource(provider="sdk", auto_start_capture=auto_start)
    source.start()
    source.poll()
    source.poll()
    assert sdk.queued == (["CommandStartCapture"] if auto_start else [])


@pytest.mark.parametrize(
    "code,message,capturing",
    [(0, "", True), (7, "Capture is Running", True), (1, "Device unavailable", False)],
)
def test_capture_result_controls_calibration(source, sdk, code, message, capturing):
    assert source.request_command("n")
    source.poll()
    sdk.reply(code=code, message=message)
    source.poll()
    assert source.follow_allowed is capturing
    assert source.request_command("c") is capturing
    assert sdk.destroyed == [7]


def test_poses_still_flow_while_start_capture_waits_for_a_reply(source, sdk):
    assert source.request_command("n")
    capture(source, sdk)
    assert source.follow_allowed


def test_stop_holds_until_n_even_with_packets_in_flight(source, sdk):
    capture(source, sdk)
    assert source.request_command("f")
    source.poll()
    sdk.reply()
    sdk.avatar()
    assert source.poll() is None
    sdk.avatar()
    assert source.poll() is None
    assert not source.follow_allowed
    assert source.request_command("n")
    capture(source, sdk)


def test_calibration_waits_for_stand_then_ten_seconds(source, sdk, capsys):
    capture(source, sdk)
    standing = []
    assert source.request_command("c", ready=lambda: bool(standing))
    for _ in range(3):
        sdk.now += 5
        sdk.avatar()
        assert source.poll() is None
    assert sdk.queued == []
    standing.append(True)
    start = sdk.now
    for offset in (0.0, 5.0, 9.99):
        sdk.now = start + offset
        source.poll()
        assert sdk.queued == []
    assert not source.request_command("c")
    sdk.now = start + 10
    source.poll()
    source.poll()
    assert sdk.queued == ["CommandCalibrateMotion"]
    output = capsys.readouterr().out
    assert "calibration starts in 10s" in output and "calibration starts in 1s" in output


def test_calibration_progress_success_and_failed_retry(source, sdk, capsys):
    source.calibration_delay_s = 0
    capture(source, sdk)
    assert source.request_command("c")
    source.poll()
    sdk.reply(replay=1)
    sdk.avatar()
    assert source.poll() is None
    sdk.reply(code=9, message="Pose rejected")
    source.poll()
    output = capsys.readouterr().out
    assert "T-Pose: countdown 3" in output
    assert "Pose rejected" in output and "complete" not in output
    assert source.request_command("c")
    source.poll()
    sdk.reply()
    source.poll()
    assert "calibration complete" in capsys.readouterr().out
    capture(source, sdk)


def test_unanswered_or_rejected_command_does_not_stop_the_source(source, sdk):
    capture(source, sdk)
    assert source.request_command("r")
    source.poll()
    sdk.now += 121
    source.poll()
    capture(source, sdk)
    sdk.reply()  # late reply with nothing pending
    source.poll()
    sdk.queue_error = "Can not queued server command"
    assert source.request_command("r")
    source.poll()
    capture(source, sdk)


def test_close_cancels_a_calibration_countdown(source, sdk):
    capture(source, sdk)
    assert source.request_command("c")
    source.poll()
    source.close()
    assert not source.request_command("n")
    assert sdk.queued == []


@pytest.mark.parametrize(
    "options",
    [{"auto_start_capture": "true"}, {"calibration_delay_s": -1},
     {"calibration_delay_s": True}, {"calibration_delay_s": float("nan")}],
)
def test_invalid_options_are_rejected(options):
    from roboparty_teleop.config import _validate_pn_input_options

    with pytest.raises(TeleopValidationError, match=next(iter(options))):
        _validate_pn_input_options(options)


def supervisor_of(runner):
    return runner._supervisor_worker.supervisor


@pytest.fixture(params=SHIPPED)
def wired(request, sdk):
    runner = UnifiedTeleopRunner(load_config(CONFIGS / request.param))
    source = attach(runner._build_polling_source(), sdk)
    worker = runner._supervisor_worker
    policy, supervisor = worker.deploy_policy, worker.supervisor
    supervisor._clock_ns = lambda: clock.now_ns
    worker.routes = {}
    clock = SimpleNamespace(now_ns=0)
    sequence = 0

    def tick(count=1):
        nonlocal sequence
        for _ in range(count):
            clock.now_ns += 20_000_000
            sequence += 1
            worker.observe(
                RobotReference(
                    sequence_id=sequence,
                    source_timestamp_ns=sequence,
                    processor=policy.processor,
                    root_position=[0.0, 0.0, 0.8],
                    root_orientation=[1.0, 0.0, 0.0, 0.0],
                    joint_position=[0.2] * 28,
                )
            )
            worker._publish_body(supervisor.decide())

    return runner, source, policy, tick


def test_c_key_stands_first_and_a_cannot_resume_until_calibrated(wired, sdk, capsys):
    runner, source, policy, tick = wired
    key = runner._keyboard.handle_key
    assert source.auto_start_capture is True and source.calibration_delay_s == 10
    capture(source, sdk)
    tick()
    assert key("a")
    tick(policy.transition_steps)
    assert policy.mode == "live"

    assert key("C")
    assert not supervisor_of(runner).released
    tick(policy.transition_steps)
    sdk.now += 60
    source.poll()
    assert sdk.queued == []
    tick()
    assert policy.mode == "idle"
    source.poll()
    sdk.now += 10
    source.poll()
    assert sdk.queued == ["CommandCalibrateMotion"]

    key("a")
    assert "A ignored" in capsys.readouterr().out
    # The ROS service obeys the same capture gate as the key.
    assert "PN-Link" in runner._request_start()
    tick(5)
    assert policy.mode == "idle"
    sdk.reply()
    source.poll()
    capture(source, sdk)
    tick(5)
    assert policy.mode == "idle"
    key("a")
    tick()
    assert policy.live_requested


def test_control_api_follow_obeys_the_capture_gate(wired, sdk):
    pytest.importorskip("zmq")
    from roboparty_teleop.control import TeleopController
    from roboparty_teleop.control import protocol as P

    runner, source, policy, tick = wired
    controller = TeleopController(runner._supervisor_worker, source="pnlink")

    def follow():
        return controller.handle({"cmd": "follow"})

    def refused():
        reply = follow()
        return reply["ok"] is False and reply["code"] == P.PN_BUSY

    tick()
    assert not source.follow_allowed
    assert refused()  # capture has not delivered data yet
    capture(source, sdk)
    tick()
    assert follow()["ok"]
    tick(policy.transition_steps)
    assert policy.mode == "live"

    # C returns to the stand, then calibrates. RoboData cannot resume meanwhile.
    assert runner._keyboard.handle_key("C")
    assert refused()
    assert not supervisor_of(runner).released
    tick(policy.transition_steps)
    sdk.now += 60
    source.poll()
    tick()
    assert policy.mode == "idle"
    source.poll()
    sdk.now += 10
    source.poll()
    assert sdk.queued == ["CommandCalibrateMotion"]
    assert refused()
    tick(5)
    assert policy.mode == "idle" and not supervisor_of(runner).released

    sdk.reply()
    source.poll()
    assert source.follow_allowed  # calibration done, capture continues
    capture(source, sdk)
    tick()
    assert follow()["ok"]
    tick()
    assert policy.live_requested


def test_rejected_key_keeps_following_and_f_returns_to_stand(wired, sdk):
    runner, source, policy, tick = wired
    key = runner._keyboard.handle_key
    capture(source, sdk)
    tick()
    key("a")
    tick(policy.transition_steps)
    assert key("n")
    source.poll()
    assert key("c")  # N is still pending
    assert policy.mode == "live"
    sdk.reply()
    source.poll()
    assert key("f")
    tick()
    assert not policy.live_requested


def test_startup_timeout_is_extended_only_by_calibration(wired, sdk):
    runner, source, _, _ = wired
    source.request_command("n")
    source.poll()
    assert runner._startup_clock(50.0, False) == 50.0
    sdk.reply()
    source.poll()
    source.request_command("c")
    sdk.now = 150.0
    source.poll()
    assert runner._startup_clock(50.0, False) == 150.0
    assert runner._startup_clock(50.0, True) == 50.0


def test_jsonl_replay_has_no_device_keys(tmp_path):
    replay = tmp_path / "pn.jsonl"
    replay.write_text("{}\n", encoding="utf-8")
    source = pnlink.PNLinkPollingSource(provider="jsonl", replay_path=replay)
    source.start()
    assert not source.request_command("n")
    assert source.follow_allowed


def test_follow_gate_never_waits_for_a_stalled_terminal(sdk):
    """The robot output thread asks this while progress may be printing."""

    import threading

    source = attach(pnlink.PNLinkPollingSource(), sdk)
    capture(source, sdk)
    answers = []
    with source._command_lock:
        thread = threading.Thread(target=lambda: answers.append(source.follow_allowed))
        thread.start()
        thread.join(1.0)
        assert answers == [True]
