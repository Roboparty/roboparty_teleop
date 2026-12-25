from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from roboparty_teleop.config import TeleopConfig, load_config
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.processors import RobotReference
from roboparty_teleop.runtime import (
    KeyboardButtons,
    ReferenceState,
    ReferenceSupervisor,
)
from roboparty_teleop.sources import SourceFrame
from roboparty_teleop.visualization.keyboard_gui import attach_keyboard_gui

CONFIGS = Path(__file__).resolve().parents[1] / "configs"

IDLE_JOINTS = (
    -0.1, 0.0, 0.0, -0.3, -0.2, 0.0,
    0.1, 0.0, 0.0, 0.3, -0.2, 0.0,
    0.0, 0.0,
    0.2, 0.2, 0.0, -1.2, 0.0, 0.0, 0.0,
    -0.2, -0.2, 0.0, 1.2, 0.0, 0.0, 0.0,
)


def _live() -> dict:
    return {
        "processor": "rp1_gmr",
        "root_position": [0.1, 0.2, 0.9],
        "root_orientation": [1.0, 0.0, 0.0, 0.0],
        "joint_position": [0.5] * 28,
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


def test_a_and_x_keys_request_start_and_stop_once_each():
    requests: list[str] = []
    keyboard = KeyboardButtons(
        on_start=lambda: requests.append("start"),
        on_stop=lambda: requests.append("stop"),
    )
    assert keyboard.handle_key("a")
    assert keyboard.handle_key("X")
    assert not keyboard.handle_key("q")
    assert requests == ["start", "stop"]


def _keyboard_gate(config: TeleopConfig, *, start_locked: bool = False):
    """Runner button path on a real Supervisor with a manual clock."""

    clock = SimpleNamespace(now_ns=1_000_000_000)
    supervisor = ReferenceSupervisor(
        stale_action="stop", start_locked=start_locked, clock_ns=lambda: clock.now_ns
    )
    runner = UnifiedTeleopRunner(config)
    runner._supervisor_worker = supervisor
    sequence = 0

    def feed(controllers=None, *, after_ms: float = 10.0) -> None:
        nonlocal sequence
        sequence += 1
        clock.now_ns += int(after_ms * 1_000_000)
        runner._observe_pad_buttons(
            SourceFrame(timestamp_ns=sequence, controllers=controllers or {})
        )
        supervisor.observe(
            RobotReference(
                sequence_id=sequence,
                source_timestamp_ns=sequence,
                processor="rp1_gmr",
                joint_position=[float(sequence)],
            )
        )

    return runner, supervisor, feed


def _pad(*, a=False, x=False):
    return {"right": {"primary_button": a}, "left": {"primary_button": x}}


@pytest.mark.parametrize("pads", [{}, _pad(), {"right": {"primary_button": None}}])
def test_keyboard_a_starts_with_silent_or_released_pads(pads):
    runner, supervisor, feed = _keyboard_gate(_supervised_config(), start_locked=True)
    for _ in range(3):
        feed(pads)
    assert supervisor.state is ReferenceState.WAIT_START
    runner._keyboard.handle_key("a")
    assert supervisor.state is ReferenceState.LIVE


def test_keyboard_a_is_refused_with_a_reason(capsys):
    runner, supervisor, feed = _keyboard_gate(_supervised_config(), start_locked=True)
    runner._keyboard.handle_key("a")
    assert "A ignored: No fresh" in capsys.readouterr().out
    feed(_pad(x=True))
    runner._keyboard.handle_key("a")
    assert "still held" in capsys.readouterr().out
    assert not supervisor.released
    feed(_pad())
    # Neither refused press may start the robot later.
    assert not supervisor.released


def test_keyboard_x_stops_while_the_pad_holds_a():
    runner, supervisor, feed = _keyboard_gate(_supervised_config())
    feed(_pad(a=True))
    runner._keyboard.handle_key("x")
    feed(_pad(a=True))
    assert supervisor.state is ReferenceState.MANUAL_STOP


@pytest.mark.parametrize("name", ["rp1_deploy/teleop_ros2_28dof.yaml", "teleop_modular_pico_body_hands.yaml"])
@pytest.mark.parametrize("controller_stop", [False, True])
def test_keyboard_a_resumes_after_each_x_without_captured_controllers(
    name, controller_stop
):
    config = load_config(CONFIGS / name)
    config = replace(
        config,
        deploy=None,
        supervision={**config.supervision, "controller_stop": controller_stop},
    )
    runner, supervisor, feed = _keyboard_gate(config)
    feed()
    assert supervisor.state is ReferenceState.LIVE

    for _ in range(2):
        runner._keyboard.handle_key("x")
        feed()
        feed()
        assert supervisor.state is ReferenceState.MANUAL_STOP
        assert supervisor.tick() is None

        runner._keyboard.handle_key("a")
        feed()
        assert supervisor.state is ReferenceState.LIVE
        assert supervisor.tick() is not None


@pytest.mark.parametrize("name", ["rp1_deploy/teleop_ros2_28dof.yaml", "teleop_modular_pico_body_hands.yaml"])
def test_keyboard_a_resumes_after_stall_without_captured_controllers(name):
    runner, supervisor, feed = _keyboard_gate(load_config(CONFIGS / name))
    feed()
    feed(after_ms=1000)
    feed()
    assert supervisor.state is ReferenceState.WAIT_REARM
    assert supervisor.tick() is None

    runner._keyboard.handle_key("a")
    assert supervisor.state is ReferenceState.LIVE


def _pico_follow(name):
    """Shipped PICO config driven by real keys, one 50 Hz tick at a time."""

    runner = UnifiedTeleopRunner(load_config(CONFIGS / name))
    worker = runner._supervisor_worker
    policy, supervisor = worker.deploy_policy, worker.supervisor
    # Follow the capture gate only where a test exercises it.
    runner._follow_allowed = lambda: True
    clock = SimpleNamespace(now_ns=1_000_000_000)
    supervisor._clock_ns = lambda: clock.now_ns
    live = {**_live(), "root_orientation": [0.8, 0.0, 0.0, 0.6]}
    body = []
    worker.routes = {policy.processor: [SimpleNamespace(publish=body.append)]}
    sequence = 0

    def tick(count=1, *, data=True):
        nonlocal sequence
        start = len(body)
        for _ in range(count):
            clock.now_ns += 20_000_000
            sequence += 1
            runner._observe_pad_buttons(SourceFrame(timestamp_ns=sequence))
            if data:
                worker.observe(
                    RobotReference(
                        sequence_id=sequence,
                        source_timestamp_ns=sequence,
                        processor=policy.processor,
                        root_position=live["root_position"],
                        root_orientation=live["root_orientation"],
                        joint_position=live["joint_position"],
                    )
                )
            worker._publish_body(supervisor.decide())
        return [
            payload["root_position"]
            + payload["root_orientation"]
            + payload["joint_position"]
            for payload in body[start:]
        ]

    return runner._keyboard.handle_key, policy, tick


def _max_step(frames):
    return max(
        abs(after - before)
        for previous, current in zip(frames, frames[1:])
        for before, after in zip(previous, current)
    )


# The largest joint gap between the stand and live test poses is 1.7 rad, so
# one of the 100 blend steps moves at most 0.017 rad.
_SMOOTH_STEP = 0.0171


@pytest.mark.parametrize("name", ["rp1_deploy/teleop_ros2_28dof.yaml", "teleop_modular_pico_body_hands.yaml"])
def test_pico_stands_until_a_then_blends_both_ways(name):
    press, policy, tick = _pico_follow(name)
    frames = tick(5)
    assert policy.mode == "idle"
    assert frames[-1][7:] == pytest.approx(IDLE_JOINTS)

    press("a")
    frames += tick(99)
    assert policy.mode == "transition"
    frames += tick(1)
    assert policy.following
    assert frames[-1][7:] == pytest.approx([0.5] * 28)
    frames += tick(5)

    press("x")
    frames += tick(99)
    assert policy.mode == "transition"
    frames += tick(20)
    assert policy.mode == "idle"
    assert frames[-1][2] == pytest.approx(0.78)
    assert frames[-1][7:] == pytest.approx(IDLE_JOINTS)
    assert _max_step(frames) <= _SMOOTH_STEP


@pytest.mark.parametrize("name", ["rp1_deploy/teleop_ros2_28dof.yaml", "teleop_modular_pico_body_hands.yaml"])
def test_pico_interrupted_transitions_do_not_jump(name):
    press, policy, tick = _pico_follow(name)
    frames = tick(1)
    for key, count in (("a", 40), ("x", 30), ("a", 10), ("a", 60), ("x", 50), ("a", 100)):
        press(key)
        frames += tick(count)
    assert policy.following
    assert frames[-1][7:] == pytest.approx([0.5] * 28)
    assert _max_step(frames) <= _SMOOTH_STEP


@pytest.mark.parametrize("name", ["rp1_deploy/teleop_ros2_28dof.yaml", "teleop_modular_pico_body_hands.yaml"])
def test_pico_data_loss_returns_to_stand_until_a(name):
    press, policy, tick = _pico_follow(name)
    frames = tick(1)
    press("a")
    frames += tick(120)
    frames += tick(20, data=False)
    assert policy.mode == "transition"
    frames += tick(120)
    assert policy.mode == "idle"
    assert frames[-1][7:] == pytest.approx(IDLE_JOINTS)

    press("a")
    frames += tick(100)
    assert policy.following
    assert _max_step(frames) <= _SMOOTH_STEP


def test_missing_captured_controller_is_not_a_release():
    runner, supervisor, feed = _keyboard_gate(_supervised_config())
    held = {"right": {"primary_button": True}}
    feed(held)
    runner._keyboard.handle_key("x")
    feed(held)
    feed()
    feed(held)
    assert supervisor.state is ReferenceState.MANUAL_STOP


@pytest.mark.parametrize("reference_only", [False, True])
def test_attach_keyboard_gui_wires_a_and_x_buttons(reference_only):
    clicks: list[object] = []

    class Button:
        def __init__(self, label: str) -> None:
            self.label = label
            self.handler = None

        def on_click(self, func):
            self.handler = func
            return func

    class Gui:
        def __init__(self) -> None:
            self.markdown: list[str] = []
            self.buttons: list[Button] = []

        def add_markdown(self, content: str):
            self.markdown.append(content)
            return self

        def add_button(self, label: str):
            button = Button(label)
            self.buttons.append(button)
            return button

    keyboard = KeyboardButtons(
        on_start=lambda: clicks.append("start"),
        on_stop=lambda: clicks.append("stop"),
        reference_only=reference_only,
    )
    gui = Gui()
    attach_keyboard_gui(gui, keyboard)
    assert gui.buttons[0].label == ("Resume reference (A)" if reference_only else "Start (A)")
    assert gui.buttons[1].label == ("Pause reference (X)" if reference_only else "Stop (X)")
    assert ("Use PICO for robot control" in gui.markdown[0]) == reference_only
    gui.buttons[0].handler(None)
    gui.buttons[1].handler(None)
    assert clicks == ["start", "stop"]


@pytest.fixture(autouse=True)
def _pico_polling(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
