"""FRAX backend: config wiring, GMR-identical targets, worker protocol, live worker."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest

from roboparty_teleop.config import (
    TeleopConfig,
    TeleopValidationError,
    inspect_yaml_body_retarget,
    load_config,
    resolve_retargeter,
)
from roboparty_teleop.contract import BODY_JOINT_NAMES
from roboparty_teleop.paths import (
    DEFAULT_FRAX_PYTHON,
    DEFAULT_RP1_28DOF_FRAX_SPHERES,
    DEFAULT_RP1_28DOF_GMR_IK_CONFIG,
    DEFAULT_RP1_28DOF_ROBOT_XML,
    DEFAULT_RP1_28DOF_URDF,
)
from roboparty_teleop.processors import FraxBodyRetargeter, RP1BodyProcessor
from roboparty_teleop.processors.rp1_fk import RP1_28DOF_JOINT_NAMES
from roboparty_teleop.runner import build_processors
from roboparty_teleop.runtime import frax_client
from roboparty_teleop.runtime.frax_client import FraxWorkerClient
from roboparty_teleop.runtime.frax_worker import GMRTargetMapper, urdf_structure

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRAX_CONFIGS = (
    PROJECT_ROOT / "configs/teleop_zmq_frax_28dof.yaml",
    PROJECT_ROOT / "configs/teleop_ros2_frax_28dof.yaml",
)


def _frax_options(**overrides):
    values = {
        "retargeter": "frax",
        "target_robot": "rp1_3_28dof",
        "joint_count": 28,
        "robot_xml": "/tmp/rp1.xml",
        "ik_config": "/tmp/xrobot_to_rp1_28dof.json",
        "frax": {"python": "/tmp/frax/bin/python", "urdf": "/tmp/rp1.urdf", "spheres": "/tmp/spheres.yml"},
    }
    values.update(overrides)
    return values


def _random_body(seed: int = 0) -> dict[str, list[np.ndarray]]:
    rng = np.random.default_rng(seed)
    body = {}
    for name in BODY_JOINT_NAMES:
        quaternion = rng.normal(size=4)
        body[name] = [rng.normal(scale=0.4, size=3) + (0.0, 0.0, 0.9), quaternion / np.linalg.norm(quaternion)]
    return body


@pytest.mark.parametrize("path", FRAX_CONFIGS, ids=lambda p: p.name)
def test_frax_launch_configs_select_frax(path, monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_ZMQ_ENDPOINT", "tcp://*:28701")
    peeked = inspect_yaml_body_retarget(path)
    assert peeked["kind"] == "frax"
    assert peeked["frax"]["python"] == "${FRAX_PYTHON}"
    config = load_config(path)
    options = config.processor_options["rp1_gmr"]
    assert resolve_retargeter("rp1_gmr", options) == "frax"
    assert options["joint_count"] == 28
    assert Path(options["ik_config"]) == DEFAULT_RP1_28DOF_GMR_IK_CONFIG
    assert Path(options["frax"]["urdf"]) == DEFAULT_RP1_28DOF_URDF
    assert Path(options["frax"]["spheres"]) == DEFAULT_RP1_28DOF_FRAX_SPHERES
    assert Path(options["frax"]["python"]) == DEFAULT_FRAX_PYTHON


def test_frax_retargeter_requires_worker_paths():
    with pytest.raises(TeleopValidationError, match="frax options mapping"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": {"retargeter": "frax"}})
    options = _frax_options()
    options["frax"] = {"urdf": "/tmp/rp1.urdf", "spheres": "/tmp/spheres.yml"}
    with pytest.raises(TeleopValidationError, match="frax.python"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": options})
    options = _frax_options()
    options.pop("ik_config")
    with pytest.raises(TeleopValidationError, match="ik_config"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": options})
    # frax.ik_config may replace the shared GMR ik_config
    options["frax"] = {**options["frax"], "ik_config": "/tmp/other.json"}
    TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": options})


def test_build_processors_selects_frax_backend_without_starting_worker():
    options = _frax_options(align_pelvis_xy_yaw=False)
    options["frax"] = {**options["frax"], "iterations": 2, "floor": "none"}
    config = TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": options})
    processor = build_processors(config)[0]
    assert isinstance(processor, RP1BodyProcessor)
    backend = processor._backend
    assert isinstance(backend, FraxBodyRetargeter)
    client = backend._client
    assert isinstance(client, FraxWorkerClient)
    assert client._process is None
    assert client.joint_names == RP1_28DOF_JOINT_NAMES
    worker = client.worker_options
    assert worker["ik_config"] == "/tmp/xrobot_to_rp1_28dof.json"
    assert worker["urdf"] == "/tmp/rp1.urdf"
    assert worker["rate_hz"] == config.rate_hz
    assert worker["iterations"] == 2 and worker["floor"] == "none"
    assert worker["joint_names"] == list(RP1_28DOF_JOINT_NAMES)


def test_rp1_urdf_matches_28dof_joint_order():
    root, children = urdf_structure(DEFAULT_RP1_28DOF_URDF)
    assert root == "base_link"
    assert set(children) == set(RP1_28DOF_JOINT_NAMES)


def test_target_mapper_matches_official_gmr():
    pytest.importorskip("mink")
    pytest.importorskip("mujoco")
    from roboparty_teleop.integrations import create_rp1_gmr

    gmr = create_rp1_gmr(
        target_robot="rp1_3_28dof",
        actual_human_height=1.68,
        robot_xml=str(DEFAULT_RP1_28DOF_ROBOT_XML),
        ik_config=str(DEFAULT_RP1_28DOF_GMR_IK_CONFIG),
    )
    with open(DEFAULT_RP1_28DOF_GMR_IK_CONFIG, encoding="utf-8") as stream:
        mapper = GMRTargetMapper(json.load(stream), human_height=1.68)
    for seed in range(5):
        body = _random_body(seed)
        gmr.update_targets({name: [pose[0].copy(), pose[1].copy()] for name, pose in body.items()})
        scaled = mapper.scaled_poses(body)
        assert set(scaled) == set(gmr.scaled_human_data)
        for name, (position, quaternion) in scaled.items():
            np.testing.assert_allclose(position, gmr.scaled_human_data[name][0], atol=1e-12)
            assert abs(abs(np.dot(quaternion, gmr.scaled_human_data[name][1])) - 1.0) < 1e-12
        positions, rotations, _ = mapper.targets(body)
        for link, position, rotation in zip(mapper.links, positions, rotations):
            target = gmr.human_body_to_task2[mapper.bodies[mapper.links.index(link)]].transform_target_to_world
            np.testing.assert_allclose(position, target.translation(), atol=1e-12)
            np.testing.assert_allclose(rotation, target.rotation().as_matrix(), atol=1e-12)


_FAKE_WORKER = textwrap.dedent(
    '''
    import json, sys
    options = json.loads(sys.argv[sys.argv.index("--config-json") + 1])
    names = options["joint_names"]
    print("library banner on stdout")  # must be skipped by the client
    print(json.dumps({"type": "ready", "dof_names": names}), flush=True)
    for line in sys.stdin:
        message = json.loads(line)
        if message["type"] == "shutdown":
            break
        if message["positions"][0][0] < -100:
            print(json.dumps({"type": "error", "seq": message["seq"], "message": "bad frame"}), flush=True)
            continue
        qpos = [0.0, 0.0, 0.8, 1.0, 0.0, 0.0, 0.0] + [0.1] * len(names)
        print(json.dumps({
            "type": "result", "seq": message["seq"], "qpos": qpos,
            "scaled_names": ["Pelvis", "NotAJoint"],
            "scaled_positions": [[1.0, 2.0, 3.0], [0.0, 0.0, 0.0]],
            "scaled_quaternions_wxyz": [[1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]],
            "solve_ms": 0.5, "qp_iters": 1, "converge_iters": 3 if message["reset"] else None,
            "floor_z": -0.1,
        }), flush=True)
    '''
)


def test_frax_client_protocol_with_fake_worker(tmp_path, monkeypatch):
    script = tmp_path / "fake_frax_worker.py"
    script.write_text(_FAKE_WORKER, encoding="utf-8")
    monkeypatch.setattr(frax_client, "WORKER_SCRIPT", script)
    client = FraxWorkerClient(
        python=sys.executable,
        worker_options={"urdf": "/tmp/rp1.urdf"},
        joint_names=RP1_28DOF_JOINT_NAMES,
        timeout_ms=5000.0,
        startup_timeout_ms=10000.0,
    )
    backend = FraxBodyRetargeter(client=client)
    try:
        backend.start()
        assert client.ready_info["dof_names"] == list(RP1_28DOF_JOINT_NAMES)
        body = _random_body()
        qpos = backend.retarget(body)
        assert qpos.shape == (35,)
        assert client.last_result["converge_iters"] == 3  # first request converges
        assert backend.last_gmr_duration_ms is not None
        scaled = backend.scaled_human_poses(body)
        assert set(scaled) == {"Pelvis"}
        np.testing.assert_allclose(scaled["Pelvis"][0], (1.0, 2.0, 3.0))
        backend.retarget(body)
        assert client.last_result["converge_iters"] is None  # later requests step
        backend.on_tracking_lost()
        assert backend.scaled_human_poses(body) is None
        backend.retarget(body)
        assert client.last_result["converge_iters"] == 3
        bad = {name: [np.full(3, -1000.0), pose[1]] for name, pose in body.items()}
        with pytest.raises(RuntimeError, match="bad frame"):
            backend.retarget(bad)
    finally:
        backend.close()
    assert client._process is None


def test_frax_client_rejects_mismatched_joint_order(tmp_path, monkeypatch):
    script = tmp_path / "fake_frax_worker.py"
    script.write_text(_FAKE_WORKER, encoding="utf-8")
    monkeypatch.setattr(frax_client, "WORKER_SCRIPT", script)
    client = FraxWorkerClient(python=sys.executable, worker_options={}, joint_names=RP1_28DOF_JOINT_NAMES)
    client.worker_options["joint_names"] = list(reversed(RP1_28DOF_JOINT_NAMES))
    with pytest.raises(RuntimeError, match="joint order"):
        client.start()
    assert client._process is None


def _quat_from_matrix(matrix: np.ndarray) -> np.ndarray:
    from scipy.spatial.transform import Rotation

    xyzw = Rotation.from_matrix(matrix).as_quat()
    return np.array((xyzw[3], xyzw[0], xyzw[1], xyzw[2]))


def _human_body_for_robot_pose(qpos: np.ndarray, mapper: GMRTargetMapper) -> dict[str, list[np.ndarray]]:
    """Invert the GMR target mapping, so the robot pose itself is the exact solution."""

    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_path(str(DEFAULT_RP1_28DOF_ROBOT_XML))
    data = mujoco.MjData(model)
    data.qpos[:] = qpos
    mujoco.mj_kinematics(model, data)
    from roboparty_teleop.runtime.frax_worker import _quat_mul, _quat_to_rmat

    scaled = {}
    for link, body in zip(mapper.links, mapper.bodies):
        link_id = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, link)
        target_q = _quat_from_matrix(data.xmat[link_id].reshape(3, 3))
        target_p = data.xpos[link_id] - _quat_to_rmat(target_q) @ mapper.pos_offsets[body]
        offset_inverse = mapper.rot_offsets[body] * np.array((1.0, -1.0, -1.0, -1.0))
        scaled[body] = (target_p, _quat_mul(target_q, offset_inverse))
    root = mapper.human_root
    root_pos = scaled[root][0] / mapper.scale[root]
    body_poses = {root: [root_pos, scaled[root][1]]}
    for body, (position, quaternion) in scaled.items():
        if body != root:
            body_poses[body] = [(position - scaled[root][0]) / mapper.scale[body] + root_pos, quaternion]
    for name in BODY_JOINT_NAMES:
        body_poses.setdefault(name, [root_pos.copy(), scaled[root][1].copy()])
    return body_poses


@pytest.mark.skipif(not DEFAULT_FRAX_PYTHON.is_file(), reason="FRAX env missing: run scripts/setup_frax_env.sh")
def test_live_frax_worker_recovers_a_reachable_robot_pose():
    joints = dict.fromkeys(RP1_28DOF_JOINT_NAMES, 0.0)
    joints.update(
        left_hip_pitch_joint=-0.3, left_hip_roll_joint=0.1, left_knee_joint=-0.5, left_ankle_pitch_joint=-0.2,
        right_hip_pitch_joint=0.3, right_hip_roll_joint=-0.1, right_knee_joint=0.5, right_ankle_pitch_joint=-0.2,
        waist_roll_joint=0.1, waist_yaw_joint=0.2,
        left_shoulder_pitch_joint=-0.4, left_shoulder_roll_joint=0.3, left_shoulder_yaw_joint=0.2,
        left_elbow_joint=-0.6, left_wrist_roll_joint=0.3, left_wrist_yaw_joint=0.2,
        right_shoulder_pitch_joint=0.4, right_shoulder_roll_joint=-0.3, right_shoulder_yaw_joint=-0.2,
        right_elbow_joint=0.6, right_wrist_roll_joint=-0.3, right_wrist_yaw_joint=-0.2,
    )  # wrist pitch stays 0: no task observes it
    yaw = np.radians(30.0)
    root = [0.1, -0.2, 0.72, np.cos(yaw / 2), 0.0, 0.0, np.sin(yaw / 2)]
    qpos = np.array(root + [joints[name] for name in RP1_28DOF_JOINT_NAMES])
    with open(DEFAULT_RP1_28DOF_GMR_IK_CONFIG, encoding="utf-8") as stream:
        mapper = GMRTargetMapper(json.load(stream), human_height=1.75)
    body = _human_body_for_robot_pose(qpos, mapper)
    backend = FraxBodyRetargeter(
        python=str(DEFAULT_FRAX_PYTHON),
        urdf=str(DEFAULT_RP1_28DOF_URDF),
        ik_config=str(DEFAULT_RP1_28DOF_GMR_IK_CONFIG),
        spheres=str(DEFAULT_RP1_28DOF_FRAX_SPHERES),
        human_height=1.75,
        joint_names=RP1_28DOF_JOINT_NAMES,
        timeout_ms=2000.0,
        startup_timeout_ms=300000.0,
    )
    try:
        backend.start()
        first = backend.retarget(body)
        assert backend.last_worker_result["converge_iters"] > 0
        for _ in range(3):
            result = backend.retarget(body)
        info = backend.last_worker_result
    finally:
        backend.close()
    for solved in (first, result):
        np.testing.assert_allclose(solved[:3], qpos[:3], atol=2e-3)
        assert abs(abs(float(np.dot(solved[3:7], qpos[3:7]))) - 1.0) < 1e-5
        np.testing.assert_allclose(solved[7:], qpos[7:], atol=5e-3)
    assert info["converge_iters"] is None and info["qp_iters"] >= 1
    assert info["floor_z"] is not None  # "auto" floor calibrated on the first frame
    assert info["solve_ms"] < 20.0
