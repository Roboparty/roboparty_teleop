from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from roboparty_teleop.config import TeleopConfig, load_config
from roboparty_teleop.deploy import DeployReferencePolicy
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
PNLINK_CONFIGS = (
    "teleop_ros2_pnlink_28dof.yaml",
    "teleop_modular_pnlink_body_hands.yaml",
)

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
        command_gate="always",
        supervision={
            "enabled": True,
            "output_rate_hz": 50,
            "delayed_after_ms": 100,
            "stale_after_ms": 200,
            "stale_action": "stop",
        },
    )


def test_a_and_x_emit_the_same_primary_edges_as_the_pads():
    levels: list[tuple[bool, bool]] = []
    keyboard = KeyboardButtons(
        on_change=lambda: levels.append(
            (keyboard.left_primary, keyboard.right_primary)
        )
    )

    keyboard.handle_key("a")
    keyboard.handle_key("X")

    assert levels == [
        (False, True),
        (False, False),
        (True, False),
        (False, False),
    ]


def test_keyboard_a_and_x_drive_deploy_start_and_stop():
    policy = DeployReferencePolicy(
        processor="rp1_gmr",
        idle_root_position=(0.0, 0.0, 0.78),
        idle_root_orientation=(1.0, 0.0, 0.0, 0.0),
        idle_joint_position=IDLE_JOINTS,
        transition_steps=0,
        source_timeout_ms=1000.0,
    )
    keyboard = KeyboardButtons(
        on_change=lambda: policy.observe_buttons(
            right_primary=keyboard.right_primary,
            left_primary=keyboard.left_primary,
        )
    )
    policy.tick(_live(), 0.0)

    keyboard.handle_key("A")
    assert policy.tick(_live(), 0.0)["joint_position"] == [0.5] * 28
    assert policy.following

    keyboard.handle_key("x")
    assert policy.tick(_live(), 0.0)["root_position"][2] == 0.78
    assert policy.mode == "idle"


def test_runner_ors_keyboard_a_onto_right_primary():
    runner = UnifiedTeleopRunner(_supervised_config())

    class ButtonRecorder:
        def __init__(self) -> None:
            self.values: list[tuple[object, object]] = []

        def observe_buttons(
            self, *, right_primary, right_secondary, left_primary
        ):
            self.values.append((left_primary, right_primary))

    recorder = ButtonRecorder()
    runner._supervisor_worker = recorder
    released = SourceFrame(
        timestamp_ns=1,
        controllers={"right": {"primary_button": False}},
    )
    runner._observe_supervisor_buttons(released)
    runner._keyboard.handle_key("a")

    assert (None, False) in recorder.values or (False, False) in [
        (left, right) for left, right in recorder.values
    ]
    assert any(right is True for _, right in recorder.values)
    assert recorder.values[-1][1] is False

    runner._keyboard.handle_key("x")
    assert any(left is True for left, _ in recorder.values)


def test_keyboard_or_does_not_clear_a_held_controller_button():
    runner = UnifiedTeleopRunner(_supervised_config())
    held = SourceFrame(
        timestamp_ns=1,
        controllers={"right": {"primary_button": True}},
    )
    runner._last_button_frame = held
    merged = runner._overlay_keyboard_buttons(held)
    assert runner._raw_button(merged, "right", "primary") is True

    runner._keyboard.set_right_primary(True)
    released = SourceFrame(
        timestamp_ns=2,
        controllers={"right": {"primary_button": False}},
    )
    merged = runner._overlay_keyboard_buttons(released)
    assert runner._raw_button(merged, "right", "primary") is True


def _keyboard_gate(config: TeleopConfig):
    """Runner button path on a real Supervisor with a manual clock."""

    clock = SimpleNamespace(now_ns=1_000_000_000)
    supervisor = ReferenceSupervisor(
        stale_action="stop", clock_ns=lambda: clock.now_ns
    )
    runner = UnifiedTeleopRunner(config)
    runner._supervisor_worker = supervisor
    sequence = 0

    def feed(controllers=None, *, after_ms: float = 10.0) -> None:
        nonlocal sequence
        sequence += 1
        clock.now_ns += int(after_ms * 1_000_000)
        runner._observe_supervisor_buttons(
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


@pytest.mark.parametrize("name", PNLINK_CONFIGS)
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


@pytest.mark.parametrize("name", PNLINK_CONFIGS)
def test_keyboard_a_resumes_after_stall_without_captured_controllers(name):
    runner, supervisor, feed = _keyboard_gate(load_config(CONFIGS / name))
    feed()
    feed(after_ms=1000)
    feed()
    assert supervisor.state is ReferenceState.WAIT_REARM
    assert supervisor.tick() is None

    runner._keyboard.handle_key("a")
    assert supervisor.state is ReferenceState.LIVE


def _pn_follow(name):
    """Shipped PN-Link config driven by real keys, one 50 Hz tick at a time."""

    runner = UnifiedTeleopRunner(load_config(CONFIGS / name))
    policy = runner._supervisor_worker.deploy_policy
    live = {**_live(), "root_orientation": [0.8, 0.0, 0.0, 0.6]}

    def tick(count=1, *, age_ms=0.0):
        frames = []
        for _ in range(count):
            # The source thread reports released levels between key taps.
            runner._observe_supervisor_buttons(SourceFrame(timestamp_ns=1))
            payload = policy.tick(live, age_ms)
            frames.append(
                payload["root_position"]
                + payload["root_orientation"]
                + payload["joint_position"]
            )
        return frames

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


@pytest.mark.parametrize("name", PNLINK_CONFIGS)
def test_pnlink_stands_until_a_then_blends_both_ways(name):
    press, policy, tick = _pn_follow(name)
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


@pytest.mark.parametrize("name", PNLINK_CONFIGS)
def test_pnlink_interrupted_transitions_do_not_jump(name):
    press, policy, tick = _pn_follow(name)
    frames = tick(1)
    for key, count in (("a", 40), ("x", 30), ("a", 10), ("a", 60), ("x", 50), ("a", 100)):
        press(key)
        frames += tick(count)
    assert policy.following
    assert frames[-1][7:] == pytest.approx([0.5] * 28)
    assert _max_step(frames) <= _SMOOTH_STEP


@pytest.mark.parametrize("name", PNLINK_CONFIGS)
def test_pnlink_data_loss_returns_to_stand_until_a(name):
    press, policy, tick = _pn_follow(name)
    frames = tick(1)
    press("a")
    frames += tick(120)
    frames += tick(20, age_ms=200.0)
    frames += tick(100)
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
        on_change=lambda: clicks.append(keyboard.right_primary), reference_only=reference_only)
    gui = Gui()
    attach_keyboard_gui(gui, keyboard)
    assert gui.buttons[0].label == ("Resume reference (A)" if reference_only else "Start (A)")
    assert gui.buttons[1].label == ("Pause reference (X)" if reference_only else "Stop (X)")
    assert ("Use PICO for robot control" in gui.markdown[0]) == reference_only
    gui.buttons[0].handler(None)
    assert True in clicks
    gui.buttons[1].handler(None)
    assert keyboard.left_primary is False
