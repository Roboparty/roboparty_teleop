"""Per-hand open pose, validation, freshness, and process isolation."""

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import threading
import time

import numpy as np
import pytest

from roboparty_teleop.acquisition import AcquisitionPlan
from roboparty_teleop.config import TeleopConfig, config_to_effective_dict, load_config
from roboparty_teleop.contract import TeleopValidationError
from roboparty_teleop.deploy.hands import HandOutputPolicy
from roboparty_teleop.processors import RPHandProcessor, RobotReference, rphand
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.runtime.component_delta import SourceComponentTracker
from roboparty_teleop.runtime.lanes import SpawnLane, without_ros_paths
from roboparty_teleop.sources import SourceFrame, pnlink
from tests.test_pnlink_commands import FakeSDK

CONFIGS = Path(__file__).resolve().parents[1] / "configs"
PNLINK = CONFIGS / "teleop_modular_pnlink_body_hands.yaml"
PICO = CONFIGS / "teleop_modular_pico_body_hands.yaml"
OPEN = (8000, 0, 0, 0, 0, 0)
GRIP = (0, 10000, 10000, 10000, 10000, 10000)


# --- open pose and blend ---


def _tick(policy, now_s, counts=GRIP, **state):
    state = {"released": False, "lost": False, "release_id": 1, **state}
    return policy.tick(counts, now_s=now_s, **state)


def test_blend_starts_at_the_last_command_and_takes_the_configured_time():
    policy = HandOutputPolicy(OPEN, transition_s=0.3)
    assert _tick(policy, 0.0, counts=None) == OPEN
    assert _tick(policy, 1.0, released=True) == OPEN
    assert _tick(policy, 1.15, released=True) == (4000, 5000, 5000, 5000, 5000, 5000)
    assert not policy.is_settled(1)
    # X in the middle of a blend turns around without a jump.
    assert _tick(policy, 1.15) == (4000, 5000, 5000, 5000, 5000, 5000)
    assert _tick(policy, 1.45) == OPEN
    assert _tick(policy, 2.0, released=True, release_id=2) == OPEN
    assert _tick(policy, 2.31, released=True, release_id=2) == GRIP
    assert policy.is_settled(2) and not policy.is_settled(1)


def test_lost_hand_sends_nothing_and_resumes_from_its_held_pose():
    policy = HandOutputPolicy(OPEN, transition_s=0.3)
    _tick(policy, 0.0, released=True)
    assert _tick(policy, 0.3, released=True) == GRIP
    assert _tick(policy, 0.4, lost=True) is None
    assert _tick(policy, 9.0, counts=OPEN, released=True, release_id=2) == GRIP
    assert _tick(policy, 9.3, counts=OPEN, released=True, release_id=2) == OPEN


def test_hand_lost_before_the_blend_ended_opens_from_where_it_was():
    policy = HandOutputPolicy(OPEN, transition_s=0.3)
    _tick(policy, 0.0, released=True)
    _tick(policy, 0.15, released=True)
    assert _tick(policy, 0.2, lost=True) is None
    assert _tick(policy, 5.0) == (4000, 5000, 5000, 5000, 5000, 5000)
    assert _tick(policy, 5.3) == OPEN


def test_hold_option_never_sends_an_open_hand_on_the_first_a():
    policy = HandOutputPolicy(OPEN, transition_s=0.3, open_on_stop=False)
    assert _tick(policy, 0.0) is None
    # The hand may already hold something, so nothing but the grip may be sent.
    assert {_tick(policy, 1.0 + step / 10, released=True) for step in range(5)} == {GRIP}
    assert _tick(policy, 2.0) is None
    # From now on the last command is known, and a new start blends from it.
    assert _tick(policy, 3.0, counts=OPEN, released=True, release_id=2) == GRIP
    assert _tick(policy, 3.3, counts=OPEN, released=True, release_id=2) == OPEN


# --- PN-Link source ---


def _joint(parent, position=(1.0, 0.0, 0.0), wxyz=(1.0, 0.0, 0.0, 0.0)):
    return {"parent": parent, "position": list(position), "wxyz": list(wxyz)}


def _records(**bad):
    """A full avatar with both gloves; ``bad`` replaces the position of a joint."""

    joints = dict(pnlink.PN_PARENTS)
    for side in ("Left", "Right"):
        joints[f"{side}HandThumb1"] = f"{side}Hand"
        joints[f"{side}InHandIndex"] = f"{side}Hand"
    return [
        pnlink.PNJointRecord(name, bad.get(name, (0.0, 1.0, 0.0)), (1.0, 0.0, 0.0, 0.0), parent)
        for name, parent in joints.items()
    ]


@pytest.fixture
def sdk_poll(monkeypatch):
    sdk = FakeSDK()
    source = pnlink.PNLinkPollingSource(
        acquisition_plan=AcquisitionPlan.from_input(("body", "hands"))
    )
    source._api, source._app, source._started = sdk.api, sdk.app, True

    def poll(records):
        monkeypatch.setattr(pnlink, "_extract_avatar_joints", lambda *_args: records)
        sdk.avatar()
        return source.poll()

    return poll


NAN = (float("nan"), 0.0, 0.0)


@pytest.mark.parametrize(
    "bad, body, hands",
    [
        ({}, True, {"left", "right"}),
        ({"LeftHandThumb1": NAN}, True, {"right"}),
        ({"RightInHandIndex": NAN}, True, {"left"}),
        ({"Spine": NAN}, False, {"left", "right"}),
        # The wrist belongs to the arm and to its hand.
        ({"LeftHand": NAN}, False, {"right"}),
    ],
)
def test_sdk_sample_is_checked_per_channel(sdk_poll, bad, body, hands):
    frame = sdk_poll(_records(**bad))
    assert (frame.body is not None) is body
    assert set(frame.hands) == hands
    assert set(frame.component_timestamps) == ({"body"} if body else set()) | {"hands"}


def test_unknown_intermediate_body_joint_keeps_the_parent_chain(sdk_poll):
    records = [
        replace(record, parent="Spine3") if record.name == "Neck" else record
        for record in _records()
    ]
    records.append(pnlink.PNJointRecord("Spine3", (0.0, 1.0, 0.0), (1.0, 0.0, 0.0, 0.0), "Spine2"))
    assert sdk_poll(records).body is not None


def test_fully_unusable_sample_neither_crashes_nor_floods_the_terminal(sdk_poll, capsys):
    bad = _records(Hips=NAN, LeftHandThumb1=NAN, RightHandThumb1=NAN)
    for _ in range(5):
        frame = sdk_poll(bad)
        assert frame.body is None and frame.hands == {} and frame.component_timestamps == {}
    printed = capsys.readouterr().out
    for channel in ("body", "left hand", "right hand"):
        assert printed.count(f"dropped an invalid {channel} sample") == 1
    assert sdk_poll(_records()).body is not None


@pytest.mark.parametrize(
    "hand",
    [
        {},
        None,
        {"LeftHand": [[0, 0, 0], [1, 0, 0, 0]]},
        {"LeftHand": {"parent": None, "position": [0, 0, 0]}},
        {"LeftHand": _joint(None, position=(0.0, 0.0))},
        {"LeftHand": _joint(None, wxyz=(0.0, 0.0, 0.0, 0.0))},
    ],
)
def test_replay_drops_only_the_malformed_hand(tmp_path, hand):
    replay = tmp_path / "pn.jsonl"
    good = {"RightHand": _joint(None)}
    replay.write_text(
        json.dumps({
            "timestamp_ns": 7,
            "hands": {"left": hand, "right": {"pn_joints": good, "generation": 3}},
        }) + "\n",
        encoding="utf-8",
    )
    source = pnlink.PNLinkPollingSource(
        provider="jsonl",
        replay_path=replay,
        acquisition_plan=AcquisitionPlan.from_input(("hands",)),
    )
    with source:
        frame = source.poll()
    assert frame.hands == {"right": {"pn_joints": good, "generation": 3, "timestamp_ns": 7}}


# --- freshness ---


def test_a_repeated_glove_pose_is_new_because_it_arrived():
    tracker = SourceComponentTracker(("hands",))

    def frame(timestamp_ns):
        state = {"pn_joints": {"LeftHand": _joint(None)}, "timestamp_ns": timestamp_ns}
        return SourceFrame(timestamp_ns=timestamp_ns, hands={"left": state})

    tracker.observe(frame(1))
    assert tracker.observe(frame(2)) == {"hands", "hand:left"}
    assert tracker.observe(frame(2)) == frozenset()


def test_hand_processors_listen_only_to_their_own_side():
    assert RPHandProcessor(side="left").update_components == {
        "controller:left:pose", "controller:left:joy"
    }
    assert RPHandProcessor(side="right", retargeter="dexpilot").update_components == {
        "hand:right"
    }
    none = RPHandProcessor(side="left", retargeter="none")
    assert none.update_components == frozenset() and none.open_counts is None


def test_open_pose_follows_the_controller_presets():
    assert RPHandProcessor(side="left", retargeter="dexpilot").open_counts == OPEN
    custom = RPHandProcessor(
        side="left",
        controller_config={"open": [0.5, 0, 0, 0, 0, 0.1], "left": {"open": [0.2, 0, 0, 0, 0, 0]}},
    )
    assert custom.open_counts == (2000, 0, 0, 0, 0, 0)


# --- runner ---


def _pad(x, trigger=0.0):
    return {"pose": [x, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0], "trigger": trigger, "grip": 0.0,
            "primary_button": False, "secondary_button": False}


def test_runner_gives_each_hand_its_own_limit_and_open_pose():
    runner = UnifiedTeleopRunner(load_config(PICO))
    worker = runner._supervisor_worker
    assert set(worker.hand_supervisors) == set(worker.hand_policies) == {
        "rp_hand_left", "rp_hand_right"
    }
    assert {s.stale_after_ms for s in worker.hand_supervisors.values()} == {1000.0}
    assert worker.supervisor.stale_after_ms == 200.0
    assert all(policy.open_on_stop for policy in worker.hand_policies.values())


def test_runner_marks_only_the_hand_whose_sample_is_unusable():
    runner = UnifiedTeleopRunner(load_config(PICO))
    worker = runner._supervisor_worker
    left, right = (worker.hand_supervisors[f"rp_hand_{side}"] for side in ("left", "right"))
    tracker = SourceComponentTracker(("controllers",))

    def feed(step, **pads):
        frame = SourceFrame(timestamp_ns=step, controllers=pads)
        runner._process_frame(frame, changed_components=tracker.observe(frame))

    feed(1, left=_pad(0.1), right=_pad(0.1))
    assert left.request_start() is None and right.request_start() is None

    # A left update is no proof that the right controller still works.
    before = right.latest_reference()
    feed(2, left=_pad(0.2), right=_pad(0.1))
    assert left.latest_reference().sequence_id == 2
    assert right.latest_reference() is before

    feed(3, left=_pad(0.3, trigger=float("nan")), right=_pad(0.3))
    assert not left.released and right.released
    feed(4, left=_pad(0.4), right=_pad(0.4))
    assert not left.released and left.request_start() is None and left.released

    feed(5, right=_pad(0.5))
    assert not left.released and right.released


@pytest.mark.parametrize("missing_pose", [None, [0.0] * 7])
def test_disconnected_controller_defaults_never_arm_a_hand(missing_pose):
    runner = UnifiedTeleopRunner(load_config(PICO))
    worker = runner._supervisor_worker
    tracker = SourceComponentTracker(("controllers",))

    def feed(step, left):
        frame = SourceFrame(timestamp_ns=step, controllers={"left": left, "right": _pad(step)})
        runner._process_frame(frame, changed_components=tracker.observe(frame))

    # Before the headset connects the SDK may expose zero axes and no usable pose.
    disconnected = {"trigger": 0.0, "grip": 0.0}
    if missing_pose is not None:
        disconnected["pose"] = missing_pose
    feed(1, disconnected)
    hands = worker.control_snapshot().hands
    assert not hands["left"]["fresh"] and hands["right"]["fresh"]
    left = worker.hand_supervisors["rp_hand_left"]
    assert left.latest_reference() is None
    feed(2, _pad(0.1))
    assert left.request_start() is None and left.released
    feed(3, disconnected)
    assert not left.released and not worker.control_snapshot().hands["left"]["fresh"]
    feed(4, _pad(0.2))
    assert not left.released and left.request_start() is None


def test_bad_pico_body_frame_is_dropped_and_the_hands_continue():
    runner = UnifiedTeleopRunner(load_config(PICO))
    worker = runner._supervisor_worker
    body = [[0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0] for _ in range(24)]
    body[3][0] = float("nan")
    frame = SourceFrame(timestamp_ns=1, body=body, controllers={"left": _pad(0.1)})
    runner._process_frame(
        frame, changed_components=SourceComponentTracker(("body", "controllers")).observe(frame)
    )
    assert worker.supervisor.latest_reference() is None
    assert worker.hand_supervisors["rp_hand_left"].latest_reference() is not None


@pytest.mark.parametrize("config, body", [(PICO, "rp1_gmr"), (PNLINK, "rp1_body")])
def test_body_loss_does_not_restart_the_hand_solvers(config, body):
    runner = UnifiedTeleopRunner(load_config(config))
    resets = []
    for processor in runner.pipeline.processors:
        processor.on_tracking_lost = lambda name=processor.name: resets.append(name)
    runner._on_input_stale()
    assert resets == [body]


def test_pad_buttons_reach_a_hand_next_to_a_ufo_output():
    runner = UnifiedTeleopRunner(
        TeleopConfig(
            components=("body", "controllers"),
            source_mode="callback",
            processors=("rp1_gmr", "rp_hand_left"),
            processor_options={"rp1_gmr": {"robot_xml": "r", "ik_config": "i"}},
            outputs=(
                {"type": "ros2_ufo_latent", "processor": "rp1_gmr", "topic": "/z",
                 "control_topic": "/buttons", "model": "m", "robot_xml": "r",
                 "checkpoint_id": "05"},
                {"type": "ros2_dexhand", "processor": "rp_hand_left", "topic": "/hand"},
            ),
        )
    )
    worker = runner._supervisor_worker
    channels = [worker.supervisor, worker.hand_supervisors["rp_hand_left"]]
    for channel, name in zip(channels, ("rp1_gmr", "rp_hand_left")):
        channel.observe(RobotReference(1, 1, name, joint_position=[0.0]))

    def press(side):
        for level in (False, True, False):
            pads = {name: _pad(0.0) for name in ("left", "right")}
            pads[side]["primary_button"] = level
            runner._observe_pad_buttons(SourceFrame(timestamp_ns=1, controllers=pads))
        return [channel.released for channel in channels]

    # A running encode holds the output lock; the SDK thread must not wait for it.
    held, done = threading.Event(), threading.Event()

    def encode():
        with worker._output_lock:
            held.set()
            done.wait(5.0)

    encoder = threading.Thread(target=encode)
    encoder.start()
    assert held.wait(1.0)
    try:
        started = time.monotonic()
        assert press("right") == [True, True]
        assert press("left") == [False, False]
        assert time.monotonic() - started < 1.0
    finally:
        done.set()
        encoder.join()


# --- configuration ---


def _edited(tmp_path, source, old, new):
    text = source.read_text(encoding="utf-8")
    assert old in text
    path = tmp_path / "config.yaml"
    path.write_text(text.replace(old, new), encoding="utf-8")
    return path


def test_hand_options_defaults_and_effective_config(tmp_path, monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    pn, pico = load_config(PNLINK), load_config(PICO)
    assert pn.supervision["hand_stale_after_ms"] == 300.0
    assert pico.supervision["hand_stale_after_ms"] == 1000.0
    assert pn.deploy["hand_stop"] == pico.deploy["hand_stop"] == "open"
    effective = config_to_effective_dict(pn)
    assert effective["runtime"]["hand_stale_after_ms"] == 300.0
    assert effective["deploy"]["hand_stop"] == "open"
    assert config_to_effective_dict(pico)["runtime"]["hand_stale_after_ms"] == 1000.0

    body_only = load_config(CONFIGS / "teleop_ros2_28dof.yaml")
    assert body_only.supervision["hand_stale_after_ms"] == 1000.0
    pn_body_only = load_config(CONFIGS / "teleop_ros2_pnlink_28dof.yaml")
    assert pn_body_only.supervision["hand_stale_after_ms"] == 300.0

    held = load_config(_edited(tmp_path, PICO, "hand_stop: open", "hand_stop: hold"))
    policies = UnifiedTeleopRunner(held)._supervisor_worker.hand_policies
    assert not any(policy.open_on_stop for policy in policies.values())
    with pytest.raises(TeleopValidationError, match="hand_stop"):
        load_config(_edited(tmp_path, PICO, "hand_stop: open", "hand_stop: relax"))


@pytest.mark.parametrize("value", ["0", "-1", ".nan", ".inf", "true", "300ms", "[300]"])
def test_hand_time_limit_must_be_positive_and_finite(tmp_path, value):
    path = _edited(
        tmp_path, PICO, "hand_stale_after_ms: 1000", f"hand_stale_after_ms: {value}"
    )
    with pytest.raises(TeleopValidationError, match="hand_stale_after_ms"):
        load_config(path)


def test_controller_hands_need_the_pose_that_proves_new_data(tmp_path):
    path = _edited(tmp_path, PICO, "{ pose: true,  trigger", "{ pose: false,  trigger")
    with pytest.raises(TeleopValidationError, match="controllers.pose"):
        load_config(path)


# --- ROS isolation of the hand solver ---


def make_environment_handler():
    import yaml

    def handle(_arrays, _meta, _reset):
        return {"x": np.zeros(1)}, {
            "path": list(sys.path),
            "library": os.environ.get("LD_LIBRARY_PATH"),
            "python_path": os.environ.get("PYTHONPATH"),
            "yaml": yaml.__file__,
        }

    return handle


def test_ros_paths_are_removed_but_the_interpreter_keeps_its_own(monkeypatch):
    monkeypatch.setenv("AMENT_PREFIX_PATH", f"/ws/install/pkg:{sys.prefix}")
    monkeypatch.setenv("COLCON_PREFIX_PATH", "/ws/install")
    own = f"{sys.prefix}/lib/python3.10/site-packages"
    paths = ["", "/opt/ros/humble/lib", "/opt/rosette", "/ws/install/pkg/lib", "/ws/src", own]
    assert without_ros_paths(paths) == ["", "/opt/rosette", "/ws/src", own]
    # Another interpreter has no use for the libraries of this one.
    assert without_ros_paths(paths, python="/venv/bin/python") == ["", "/opt/rosette", "/ws/src"]


@pytest.mark.parametrize(
    "python", ["/bin/python3", "/usr/bin/python3", "/opt/bin/python3", "/ws/bin/python", "python3"]
)
def test_an_interpreter_above_the_ros_directories_does_not_protect_them(monkeypatch, python):
    monkeypatch.setenv("AMENT_PREFIX_PATH", "/ws/install/pkg:/opt/ros/humble")
    paths = ["/opt/ros/humble/lib", "/ws/install/pkg/lib", "/usr/lib", "/opt/other/lib"]
    assert without_ros_paths(paths, python=python) == ["/usr/lib", "/opt/other/lib"]


def test_an_interpreter_inside_a_ros_directory_keeps_its_own(monkeypatch):
    monkeypatch.setenv("COLCON_PREFIX_PATH", "/ws/install")
    assert without_ros_paths(
        ["/ws/install/env/lib", "/ws/install/pkg/lib"], python="/ws/install/env/bin/python"
    ) == ["/ws/install/env/lib"]


def test_a_linked_interpreter_also_owns_the_prefix_it_points_to(monkeypatch, tmp_path):
    conda = tmp_path / "conda"
    (conda / "bin").mkdir(parents=True)
    (conda / "bin" / "python3.10").touch()
    (tmp_path / "venv" / "bin").mkdir(parents=True)
    python = tmp_path / "venv" / "bin" / "python"
    python.symlink_to(conda / "bin" / "python3.10")
    monkeypatch.setenv("AMENT_PREFIX_PATH", str(conda))
    assert without_ros_paths([f"{conda}/lib"], python=str(python)) == [f"{conda}/lib"]


def test_external_solver_starts_without_ros_libraries(monkeypatch):
    environments = []

    class Lane:
        def __init__(self, *, env, **_options):
            environments.append(env)

        def start(self):
            pass

    monkeypatch.setattr(rphand, "ExternalPythonLane", Lane)
    monkeypatch.setenv("AMENT_PREFIX_PATH", f"/opt/ros/humble:{sys.prefix}")
    for library in (f"/opt/ros/humble/lib:{sys.prefix}/lib:/opt/other/lib", "/opt/ros/humble/lib"):
        monkeypatch.setenv("LD_LIBRARY_PATH", library)
        RPHandProcessor(
            side="left", retargeter="dexpilot", execution="external_python", python="/bin/python3"
        ).start()
    assert [env.get("LD_LIBRARY_PATH") for env in environments] == ["/opt/other/lib", None]


@pytest.mark.parametrize("isolate", [True, False])
def test_spawned_worker_can_drop_the_ros_environment(monkeypatch, tmp_path, isolate):
    # A workspace may ship a module that this package imports while it starts.
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "yaml.py").write_text("def __getattr__(name):\n    return type(name, (), {})\n")
    library = "/opt/ros/humble/lib:/opt/other/lib"
    python_path = f"{workspace}:/opt/ros/humble/lib/python3.10/site-packages:/opt/other/python"
    monkeypatch.setenv("AMENT_PREFIX_PATH", str(workspace))
    monkeypatch.setenv("LD_LIBRARY_PATH", library)
    monkeypatch.setenv("PYTHONPATH", python_path)
    monkeypatch.syspath_prepend("/opt/ros/humble/lib/python3.10/site-packages")
    monkeypatch.syspath_prepend(str(workspace))
    parent_path = list(sys.path)
    lane = SpawnLane(
        "tests.test_hands:make_environment_handler",
        startup_timeout_s=30.0,
        call_timeout_s=5.0,
        isolate_from_ros=isolate,
    )
    with lane:
        seen = lane.call({"x": np.zeros(1)}).meta
    assert os.environ["LD_LIBRARY_PATH"] == library
    assert os.environ["PYTHONPATH"] == python_path
    assert sys.path == parent_path
    assert any(path.startswith("/opt/ros/") for path in seen["path"]) is not isolate
    assert seen["library"] == ("/opt/other/lib" if isolate else library)
    assert seen["python_path"] == ("/opt/other/python" if isolate else python_path)
    assert (seen["yaml"] == str(workspace / "yaml.py")) is not isolate
