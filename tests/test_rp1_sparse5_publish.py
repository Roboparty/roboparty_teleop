from __future__ import annotations

from pathlib import Path
from queue import Queue
import sys
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

from roboparty_teleop.config import load_config
from roboparty_teleop.paths import DEFAULT_RP1_28DOF_ROBOT_XML
from roboparty_teleop.processors.rp1_fk import RP1_SPARSE5_BODY_NAMES
import roboparty_teleop.runner as runtime
import roboparty_teleop.sinks.ros2 as ros2
from roboparty_teleop.sources import XRobotPollingSource


DEPLOY_PROFILE = Path(__file__).resolve().parents[1] / "configs/rp1_deploy/teleop_ros2_28dof.yaml"
DENSE_TOPIC = "/tracking/current_reference"
SPARSE_TOPIC = "/tracking/sparse5_reference"


class FakeSdk:
    def __init__(self):
        self.timestamp = 1_000_000_000
        self.closed = False

    def init(self):
        pass

    def close(self):
        self.closed = True

    def is_body_data_available(self):
        self.timestamp += 20_000_000
        return True

    def get_time_stamp_ns(self):
        return self.timestamp

    def get_body_timestamp_ns(self):
        return self.timestamp

    def get_body_joints_timestamp(self):
        return [self.timestamp] * 24

    def get_body_joints_pose(self):
        return [[0.001 * joint, 0.01 * joint, 0.85, 0, 0, 0, 1] for joint in range(24)]

    def get_A_button(self):
        return False

    def get_X_button(self):
        return False


class FakeRosNode:
    def __init__(self):
        self.publishers = []
        self.destroyed_publishers = []
        self.messages = Queue()
        self.destroyed = False

    def resolve_topic_name(self, name):
        return name

    def create_publisher(self, _message_type, topic, qos):
        def publish(message):
            values = np.asarray(message.data, dtype=np.float32)
            self.messages.put((topic, values))

        publisher = SimpleNamespace(topic=topic, qos=qos, publish=publish)
        self.publishers.append(publisher)
        return publisher

    def destroy_publisher(self, publisher):
        self.destroyed_publishers.append(publisher)

    def destroy_node(self):
        self.destroyed = True


class StubSparse5Viewer:
    def __init__(self):
        self.poses = Queue()
        self.started = False
        self.closed = False

    def start(self):
        assert not self.started
        self.started = True

    def update_pose(self, poses):
        assert self.started and not self.closed
        self.poses.put(np.array(poses, copy=True))

    def close(self):
        assert self.started and not self.closed
        self.closed = True


@pytest.mark.parametrize("with_viewer", [False, True], ids=["headless", "with-viewer"])
def test_sparse5_and_dense_reference_follow_the_same_deploy_tick(monkeypatch, tmp_path, with_viewer):
    mujoco = pytest.importorskip("mujoco")
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_28DOF_ROBOT_XML", str(DEFAULT_RP1_28DOF_ROBOT_XML))
    profile = yaml.safe_load(DEPLOY_PROFILE.read_text(encoding="utf-8"))
    if "capture" in profile["input"]:
        profile["input"]["capture"]["controllers"] = {"pose": False, "primary": True}
        profile["input"]["capture"].pop("hands", None)
        profile["input"]["capture"].pop("head", None)
        profile["input"]["capture"].pop("motion_trackers", None)
    else:
        profile["input"]["components"] = ["body", "controllers"]
        profile["input"]["controllers"] = {"pose": False, "primary": True}
        profile["input"].pop("hands")
    profile["deploy"].update(
        services=False, transition_steps=3, source_timeout_ms=5000,
        publish_root_height_offset=-0.08, publish_root_pitch_offset=-0.2,
    )
    path = tmp_path / "deploy.yaml"
    path.write_text(yaml.safe_dump(profile), encoding="utf-8")
    viewer_options = {"sparse5_view": True} if with_viewer else {}
    config = load_config(path, sparse5=True, **viewer_options)
    assert len(config.outputs) == 1
    assert config.outputs[0]["sparse5_topic"] == SPARSE_TOPIC
    assert not config.visualization["enabled"]
    assert not config.pico_topics["enabled"]

    idle = np.concatenate(tuple(config.deploy[key] for key in (
        "idle_root_position", "idle_root_orientation", "idle_joint_position",
    )))
    live = idle.copy()
    live[:3] = [0.4, -0.1, 0.97]
    live[-1] = 0.36
    monkeypatch.setattr(runtime, "create_rp1_gmr", lambda **_: SimpleNamespace(retarget=lambda _: live.copy()))
    monkeypatch.setattr(runtime, "restore_default_signals", lambda: None)

    nodes = []

    def create_node(_name):
        node = FakeRosNode()
        nodes.append(node)
        return node

    monkeypatch.setitem(sys.modules, "rclpy", SimpleNamespace(ok=lambda: True, create_node=create_node))
    monkeypatch.setitem(sys.modules, "std_msgs.msg", SimpleNamespace(Float32MultiArray=SimpleNamespace))
    monkeypatch.setattr(ros2, "resolve_ros2_qos", lambda qos: qos)
    monkeypatch.setitem(sys.modules, "viser", None)
    viewers = []

    def create_viewer():
        viewer = StubSparse5Viewer()
        viewers.append(viewer)
        return viewer

    monkeypatch.setitem(
        sys.modules,
        "roboparty_teleop.visualization.sparse5",
        SimpleNamespace(Sparse5Viewer=create_viewer),
    )

    model = mujoco.MjModel.from_xml_path(str(DEFAULT_RP1_28DOF_ROBOT_XML))
    kinematics = mujoco.MjData(model)
    body_ids = [model.body(name).id for name in RP1_SPARSE5_BODY_NAMES]

    def checked_frame():
        dense_topic, dense = nodes[0].messages.get(timeout=1)
        sparse_topic, sparse = nodes[0].messages.get(timeout=1)
        assert (dense_topic, sparse_topic) == (DENSE_TOPIC, SPARSE_TOPIC)
        assert dense.shape == (35,)
        assert sparse.shape == (42,)
        kinematics.qpos[:] = dense
        mujoco.mj_kinematics(model, kinematics)
        poses = np.column_stack((kinematics.xpos[body_ids], kinematics.xquat[body_ids]))
        np.testing.assert_allclose(sparse.reshape(6, 7), poses, atol=1e-6)
        if with_viewer:
            shown = viewers[0].poses.get(timeout=1)
            assert shown.shape == (6, 7)
            np.testing.assert_array_equal(shown, sparse.reshape(6, 7))
        return dense

    def until_wrist_angle(angle):
        frames = []
        for _ in range(15):
            frames.append(checked_frame())
            if np.isclose(frames[-1][-1], angle):
                return frames
        pytest.fail(f"The RP1 reference did not reach wrist pitch {angle}")

    sdk = FakeSdk()
    runner = runtime.UnifiedTeleopRunner(config, sdk=sdk)
    runner._open()
    try:
        assert len(nodes) == 1
        assert len(viewers) == int(with_viewer)
        if with_viewer:
            assert viewers[0].started
        assert [(publisher.topic, publisher.qos) for publisher in nodes[0].publishers] == [
            (DENSE_TOPIC, "reliable_history_21"), (SPARSE_TOPIC, "reliable_history_21"),
        ]
        np.testing.assert_allclose(checked_frame(), idle)

        source = XRobotPollingSource(sdk, acquisition_plan=config.acquisition_plan)
        source.start()
        runner._source = source

        def ingest_body():
            incoming = source.poll()
            assert incoming is not None
            runner._observe_supervisor_buttons(incoming)
            runner._produce_supervised_references(incoming, changed_components=frozenset({"body"}))

        ingest_body()

        assert runner._keyboard.handle_key("a")
        entering = until_wrist_angle(live[-1])
        assert any(0 < frame[-1] < live[-1] - 1e-6 for frame in entering)
        np.testing.assert_allclose(entering[-1][:3], [0, 0, live[2] - 0.08])
        assert entering[-1][5] == pytest.approx(np.sin(-0.1))

        assert runner._keyboard.handle_key("x")
        tracked_wrist = live[-1]
        live[-1] = 0.54
        ingest_body()
        assert runner._supervisor_worker.supervisor.latest_reference().joint_position[-1] == 0.54
        returning = until_wrist_angle(idle[-1])
        assert any(0 < frame[-1] < tracked_wrist - 1e-6 for frame in returning)
        np.testing.assert_allclose(returning[-1], idle)
        np.testing.assert_allclose(checked_frame(), idle)
    finally:
        runner._close()

    assert runner._close_errors == []
    assert sdk.closed and nodes[0].destroyed
    assert {publisher.topic for publisher in nodes[0].destroyed_publishers} == {DENSE_TOPIC, SPARSE_TOPIC}
    if with_viewer:
        assert viewers[0].closed
