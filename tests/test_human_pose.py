"""`retargeter: none` and the ros2_human_pose output."""

from __future__ import annotations

from dataclasses import replace
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from roboparty_teleop.config import TeleopConfig, load_config
from roboparty_teleop.contract import BODY_JOINT_NAMES, TeleopValidationError
from roboparty_teleop.normalizer import PNLinkFrameNormalizer, XRobotFrameNormalizer
from roboparty_teleop.processors import RP1BodyProcessor
from roboparty_teleop.runner import UnifiedTeleopRunner, build_processors
from roboparty_teleop.runtime import TeleopPipeline
from roboparty_teleop.sinks import Ros2HumanPoseSink, build_sim2real_motion_payload
from roboparty_teleop.sources import SourceFrame
from roboparty_teleop.sources.pnlink import PN_BODY_JOINT_NAMES

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _config(output_type: str = "ros2_human_pose", *, source: str = "pico", **overrides):
    values = dict(
        source=source,
        components=("body", "controllers") if source == "pico" else ("body",),
        processors=("rp1_body",),
        processor_options={"rp1_body": {"retargeter": "none"}},
        outputs=(
            {"type": output_type, "processor": "rp1_body", "topic": "/human/body_reference"},
        ),
    )
    values.update(overrides)
    return TeleopConfig(**values)


def _pico(stamp: int = 1, *, x: float = 0.0, left_wrist_height: float = 1.0):
    body = [
        [x, left_wrist_height if name == "Left_Wrist" else 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        for name in BODY_JOINT_NAMES
    ]
    return SourceFrame(
        timestamp_ns=stamp,
        body_timestamp_ns=stamp,
        body=body,
        component_timestamps={"body": stamp},
    )


def _ros_types(monkeypatch):
    def message():
        return SimpleNamespace(
            header=SimpleNamespace(stamp=SimpleNamespace(sec=0, nanosec=0), frame_id=""),
            joint_names=[],
            transforms=[],
        )

    def transform():
        return SimpleNamespace(
            translation=SimpleNamespace(x=0.0, y=0.0, z=0.0),
            rotation=SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0),
        )

    monkeypatch.setitem(sys.modules, "rclpy", SimpleNamespace(ok=lambda: True))
    monkeypatch.setitem(
        sys.modules, "sensor_msgs.msg", SimpleNamespace(MultiDOFJointState=message)
    )
    monkeypatch.setitem(
        sys.modules, "geometry_msgs.msg", SimpleNamespace(Transform=transform)
    )


def _open_sink(monkeypatch):
    _ros_types(monkeypatch)
    sent = []
    node = SimpleNamespace(
        create_publisher=lambda *_args: SimpleNamespace(publish=sent.append),
        destroy_publisher=lambda _publisher: None,
    )
    sink = Ros2HumanPoseSink("/human/body_reference", node=node)
    sink.open()
    return sink, sent


def test_pico_joints_are_published_by_name_and_follow_the_operator(monkeypatch):
    processor = build_processors(_config())[0]
    normalizer = XRobotFrameNormalizer()
    sink, sent = _open_sink(monkeypatch)
    for stamp, height in ((1, 1.0), (2, 1.4)):
        reference = processor.process(
            normalizer.normalize(_pico(stamp, left_wrist_height=height))
        )
        # No robot joints exist, so nothing can be mistaken for a joint target.
        assert reference.joint_position is None and reference.root_position is None
        sink.publish(TeleopPipeline._encode_reference(reference))
    before, after = sent
    assert before.joint_names == list(BODY_JOINT_NAMES)
    assert before.header.frame_id == "xrobot_right_handed"
    assert before.header.stamp.sec > 1_500_000_000
    wrist = BODY_JOINT_NAMES.index("Left_Wrist")
    lift = after.transforms[wrist].translation.z - before.transforms[wrist].translation.z
    assert lift == pytest.approx(0.4)
    rotation = before.transforms[0].rotation
    assert np.linalg.norm([rotation.x, rotation.y, rotation.z, rotation.w]) == pytest.approx(1.0)


def test_stamp_is_the_receive_time_not_the_processing_time():
    frame = replace(_pico(), received_wall_time_ns=1_700_000_000_123_456_789)
    reference = build_processors(_config())[0].process(XRobotFrameNormalizer().normalize(frame))
    assert reference.human_pose["received_timestamp_ns"] == 1_700_000_000_123_456_789


def test_orientation_is_reordered_from_wxyz_to_ros_xyzw(monkeypatch):
    sink, sent = _open_sink(monkeypatch)
    sink.publish({"human_pose": {
        "joint_names": ("a",), "position": [[1.0, 2.0, 3.0]],
        "orientation": [[0.5, 0.1, 0.2, 0.3]], "frame_id": "f",
        "received_timestamp_ns": 1_500_000_007,
    }})
    rotation = sent[0].transforms[0].rotation
    assert (rotation.w, rotation.x, rotation.y, rotation.z) == (0.5, 0.1, 0.2, 0.3)
    assert (sent[0].header.stamp.sec, sent[0].header.stamp.nanosec) == (1, 500_000_007)


def test_pnlink_joints_keep_their_own_names():
    processor = build_processors(_config(source="pnlink"))[0]
    body = {name: ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 0.0)) for name in PN_BODY_JOINT_NAMES}
    frame = PNLinkFrameNormalizer().normalize(
        SourceFrame(timestamp_ns=1, body_timestamp_ns=1, body=body, component_timestamps={"body": 1})
    )
    human = processor.process(frame).human_pose
    assert human["joint_names"] == tuple(PN_BODY_JOINT_NAMES)
    assert human["position"].shape == (len(PN_BODY_JOINT_NAMES), 3)


def test_retargeted_reference_can_carry_the_human_pose_too():
    backend = SimpleNamespace(retarget=lambda _poses: [0.0, 0.0, 0.8, 1.0, 0.0, 0.0, 0.0] + [0.1] * 24)
    frame = XRobotFrameNormalizer().normalize(_pico())
    reference = RP1BodyProcessor(backend, emit_human_pose=True).process(frame)
    assert len(reference.joint_position) == 24
    assert reference.human_pose["joint_names"] == BODY_JOINT_NAMES
    assert RP1BodyProcessor(backend).process(frame).human_pose is None


@pytest.mark.parametrize(
    "output_type",
    ["ros2_float_array", "sim2real_zmq", "sim2real_motion_zmq", "ros2_ufo_latent", "ros2_dexhand"],
)
def test_none_cannot_feed_a_robot_joint_output(output_type):
    with pytest.raises(TeleopValidationError, match="no robot joints"):
        _config(output_type)


def test_invalid_human_pose_routes_are_rejected():
    hand = {"type": "ros2_human_pose", "processor": "rp_hand_left", "topic": "/x"}
    with pytest.raises(TeleopValidationError, match="body channel"):
        _config(
            processors=("rp1_body", "rp_hand_left"),
            processor_options={
                "rp1_body": {"retargeter": "none"}, "rp_hand_left": {"retargeter": "controller"},
            },
            outputs=(hand,),
        )
    tracking = {
        "type": "ros2_float_array", "processor": "rp1_gmr", "topic": "/t",
        "qos": "reliable_history_21",
    }
    with pytest.raises(TeleopValidationError, match="stand pose exists only as robot joints"):
        _config(
            processors=("rp1_gmr",),
            processor_options={"rp1_gmr": {"robot_xml": "/tmp/a", "ik_config": "/tmp/b"}},
            outputs=(tracking, {**tracking, "type": "ros2_human_pose", "topic": "/h"}),
            deploy={"enabled": True, "idle_joint_position": [0.0] * 28,
                    "idle_root_position": [0, 0, 0.8], "idle_root_orientation": [1, 0, 0, 0]},
        )
    with pytest.raises(TeleopValidationError, match="robot_reference"):
        _config(visualization={"enabled": True, "robot_config": "/tmp/rp1.yaml",
                               "layers": {"pico_body": True, "pico_hands": False, "robot_reference": True}})


def test_human_pose_waits_for_a_and_stops_with_x():
    runner = UnifiedTeleopRunner(_config())
    worker = runner._supervisor_worker
    sent = []
    worker.routes = {"rp1_body": [SimpleNamespace(publish=sent.append)]}
    clock = [1_000_000_000]
    worker.supervisor._clock_ns = lambda: clock[0]
    stamp = 0

    def step(x: float = 0.0) -> None:
        nonlocal stamp
        stamp += 1
        clock[0] += 20_000_000
        frame = replace(_pico(stamp, x=x), received_monotonic_ns=clock[0])
        runner._process_frame(frame, changed_components=frozenset({"body"}))
        worker._publish_cycle()

    step()
    assert sent == []
    runner._keyboard.handle_key("a")
    step()
    assert len(sent) == 1
    pelvis = sent[-1]["human_pose"]["position"][0]

    runner._keyboard.handle_key("x")
    for index in range(10):
        step(0.1 * index)
    assert len(sent) == 1
    runner._keyboard.handle_key("a")
    step(0.9)
    # Walking while stopped does not move the published body on release.
    assert sent[-1]["human_pose"]["position"][0][:2] == pytest.approx(pelvis[:2])


def test_non_finite_human_pose_is_dropped():
    worker = UnifiedTeleopRunner(_config())._supervisor_worker
    reference = build_processors(_config())[0].process(XRobotFrameNormalizer().normalize(_pico()))
    assert worker.observe(reference)
    broken = {**reference.human_pose, "position": np.full((24, 3), np.nan)}
    assert not worker.observe(replace(reference, sequence_id=2, human_pose=broken))


def test_human_only_reference_is_refused_by_the_robot_encoder():
    reference = build_processors(_config())[0].process(XRobotFrameNormalizer().normalize(_pico()))
    with pytest.raises(ValueError):
        build_sim2real_motion_payload(TeleopPipeline._encode_reference(reference))


def test_yaml_loads_and_passes_the_launch_preflight(tmp_path):
    path = tmp_path / "human.yaml"
    path.write_text(
        """
input: {source: pico, mode: polling}
channels:
  body:
    retargeter: none
    output: {type: ros2_human_pose, topic: /human/body_reference, qos: reliable_latest}
""",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.supervision["enabled"] is True
    assert config.acquisition_plan.enabled("controllers", "primary")
    result = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts/preflight_body_retarget.py"),
         "--config", str(path), "--teleop-python", sys.executable],
        capture_output=True, text=True, cwd=PROJECT_ROOT, timeout=30,
    )
    assert result.returncode == 0, result.stderr
