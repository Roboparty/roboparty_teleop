"""Tests for PN-Link source, FK, pn_mink body retargeter, lanes, and config."""

from __future__ import annotations

import json
import math
from pathlib import Path
import platform
import socket
import sys

import numpy as np
import pytest

from roboparty_teleop.acquisition import AcquisitionPlan
from roboparty_teleop.config import (
    TeleopConfig,
    TeleopValidationError,
    inspect_yaml_body_retarget,
    load_config,
    resolve_retargeter,
    validate_pn_mink_options,
)
from roboparty_teleop.paths import (
    DEFAULT_PN_CALIBRATION,
    DEFAULT_PN_NEUTRAL_CALIBRATION,
    DEFAULT_PN_RP1_SDK_DIR,
    DEFAULT_RP1_28DOF_ROBOT_XML,
)
from roboparty_teleop.processors import (
    PNMinkBodyRetargeter,
    PassthroughBodyRetargeter,
    RP1BodyProcessor,
)
from roboparty_teleop.runner import build_processors
from roboparty_teleop.sources.pnlink import _resolve_sdk_dir
from roboparty_teleop.sources import (
    PNJointRecord,
    PNLinkNetworkConfig,
    PNLinkNetworkError,
    PNLinkPollingSource,
    PNLinkSDKError,
    pn_local_to_world_fk,
    preflight_pn_network,
    validate_pn_network,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_tpose_world(calibration_path: Path = DEFAULT_PN_NEUTRAL_CALIBRATION) -> dict[str, list[np.ndarray]]:
    data = json.loads(calibration_path.read_text(encoding="utf-8"))
    raw = data["source_calibration"]["source_tpose_world"]
    return {
        name: [np.asarray(pose[0], dtype=np.float64), np.asarray(pose[1], dtype=np.float64)]
        for name, pose in raw.items()
    }


def _perturbed_motion_pose(base_poses: dict[str, list[np.ndarray]], phase: float) -> dict[str, list[np.ndarray]]:
    """Create a smooth synthetic PN motion frame (small arm wave + slight hip sway)."""

    poses = {name: [pos.copy(), quat.copy()] for name, (pos, quat) in base_poses.items()}
    sway = 0.03 * math.sin(phase)
    for name in poses:
        if not name.endswith("Foot"):
            poses[name][0][1] += sway
    # Raise left wrist slightly forward and up.
    lift = 0.06 * math.sin(phase)
    poses["LeftHand"][0][0] += 0.05 * math.cos(phase)
    poses["LeftHand"][0][2] += lift
    poses["RightHand"][0][0] += 0.05 * math.sin(phase)
    poses["RightHand"][0][2] -= 0.5 * lift
    return poses


# ---------------------------------------------------------------------------
# 1. UDP preflight & network validation
# ---------------------------------------------------------------------------


def test_pn_network_validation_rejects_bad_ips_ports_and_same_ip():
    with pytest.raises(PNLinkNetworkError, match="IPv4"):
        validate_pn_network(PNLinkNetworkConfig(local_ip="not-an-ip", server_ip="10.42.0.202"))
    with pytest.raises(PNLinkNetworkError, match="unicast"):
        validate_pn_network(PNLinkNetworkConfig(local_ip="0.0.0.0", server_ip="10.42.0.202"))
    with pytest.raises(PNLinkNetworkError, match="unicast"):
        validate_pn_network(PNLinkNetworkConfig(local_ip="224.0.0.1", server_ip="10.42.0.202"))
    with pytest.raises(PNLinkNetworkError, match="unicast"):
        validate_pn_network(PNLinkNetworkConfig(local_ip="255.255.255.255", server_ip="10.42.0.202"))
    with pytest.raises(PNLinkNetworkError, match="must differ"):
        validate_pn_network(PNLinkNetworkConfig(local_ip="127.0.0.1", server_ip="127.0.0.1"))
    for bad_port in (0, -1, 65536, True):
        with pytest.raises(PNLinkNetworkError, match="port"):
            validate_pn_network(
                PNLinkNetworkConfig(
                    local_ip="127.0.0.1",
                    local_port=bad_port,  # type: ignore[arg-type]
                    server_ip="10.42.0.202",
                )
            )


def test_preflight_pn_network_probes_local_udp_bind():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as holder:
        holder.bind(("127.0.0.1", 0))
        busy_port = holder.getsockname()[1]
        with pytest.raises(PNLinkNetworkError, match="already in use"):
            preflight_pn_network(
                PNLinkNetworkConfig(
                    local_ip="127.0.0.1",
                    local_port=busy_port,
                    server_ip="127.0.0.2",
                    server_port=8080,
                )
            )

    # Now that holder is closed, the same loopback port should bind cleanly.
    validated = preflight_pn_network(
        PNLinkNetworkConfig(
            local_ip="127.0.0.1",
            local_port=busy_port,
            server_ip="127.0.0.2",
            server_port=8080,
        )
    )
    assert validated.local_ip == "127.0.0.1"
    assert validated.local_port == busy_port


# ---------------------------------------------------------------------------
# 2. PN local-to-world FK math verification
# ---------------------------------------------------------------------------


def test_pn_local_to_world_fk_axis_permutation_and_chain():
    # Native axes: +X left, +Y up, +Z forward, cm.
    # Canonical axes: +X forward, +Y left, +Z up, m.
    # Root rotated +90 deg around native +Y (which is canonical +Z yaw).
    angle = math.pi / 2.0
    q_native_root = (math.cos(angle / 2.0), 0.0, math.sin(angle / 2.0), 0.0)
    # Child offset is +100 cm along native +Z (forward) -> canonical (1, 0, 0).
    # After +90 deg yaw about canonical +Z, (1, 0, 0) rotates to (0, 1, 0).
    records = [
        PNJointRecord(
            name="Hips",
            position=(10.0, 90.0, 20.0),  # native (x=10, y=90, z=20) cm -> canonical (0.2, 0.1, 0.9) m
            quaternion_wxyz=q_native_root,
            parent=None,
        ),
        PNJointRecord(
            name="Spine",
            position=(0.0, 0.0, 100.0),  # native +100 cm Z -> canonical +1.0 m X
            quaternion_wxyz=(1.0, 0.0, 0.0, 0.0),
            parent="Hips",
        ),
    ]
    world = pn_local_to_world_fk(records, position_scale=0.01, native_axes=True)

    np.testing.assert_allclose(world["Hips"][0], [0.20, 0.10, 0.90], atol=1e-12)
    # Conjugated quaternion: [w, z, x, y] = [cos(pi/4), 0, 0, sin(pi/4)] (yaw about +Z).
    expected_q = np.array([math.cos(angle / 2.0), 0.0, 0.0, math.sin(angle / 2.0)])
    np.testing.assert_allclose(world["Hips"][1], expected_q, atol=1e-12)
    np.testing.assert_allclose(world["Spine"][0], [0.20, 1.10, 0.90], atol=1e-12)
    np.testing.assert_allclose(world["Spine"][1], expected_q, atol=1e-12)


def test_pn_local_to_world_fk_rejects_nonfinite_zero_quat_and_cycles():
    with pytest.raises(ValueError, match="finite"):
        pn_local_to_world_fk(
            [PNJointRecord("Hips", (float("nan"), 0.0, 0.0), (1.0, 0.0, 0.0, 0.0), None)]
        )
    with pytest.raises(ValueError, match="zero-norm"):
        pn_local_to_world_fk(
            [PNJointRecord("Hips", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0), None)]
        )
    with pytest.raises(ValueError, match="cycle"):
        pn_local_to_world_fk(
            [
                PNJointRecord("A", (0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0), "B"),
                PNJointRecord("B", (0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0), "A"),
            ]
        )
    with pytest.raises(ValueError, match="missing parent"):
        pn_local_to_world_fk(
            [PNJointRecord("Spine", (0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0), "Hips")]
        )


# ---------------------------------------------------------------------------
# 3. PNLinkPollingSource: jsonl replay, generation tracking, AcquisitionPlan
# ---------------------------------------------------------------------------


def test_pnlink_polling_source_jsonl_replay_generation_and_acquisition_plan(tmp_path):
    replay_file = tmp_path / "pn_replay.jsonl"
    lines = [
        {
            "timestamp_ns": 10_000_000,
            "local_joints": [
                {
                    "name": "Hips",
                    "position": [0.0, 91.0, 0.0],
                    "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
                    "parent": None,
                },
                {
                    "name": "Spine",
                    "position": [0.0, 10.0, 0.0],
                    "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
                    "parent": "Hips",
                },
            ],
            "hands": {"left": {"LeftHandThumb1": [[0.1, 0.2, 1.0], [1.0, 0.0, 0.0, 0.0]]}},
        },
        {
            "timestamp_ns": 20_000_000,
            "local_joints": [
                {
                    "name": "Hips",
                    "position": [5.0, 91.0, 10.0],
                    "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
                    "parent": None,
                },
            ],
            "hands": {"left": {"LeftHandThumb1": [[0.1, 0.2, 1.0], [1.0, 0.0, 0.0, 0.0]]}},
        },
    ]
    replay_file.write_text("\n".join(json.dumps(item) for item in lines) + "\n", encoding="utf-8")

    # Body-only plan: hands must be filtered out.
    body_only_plan = AcquisitionPlan.from_input(("body",))
    source = PNLinkPollingSource(
        provider="jsonl",
        replay_path=replay_file,
        rate_hz=100.0,
        acquisition_plan=body_only_plan,
    )
    assert source.generation == 0
    source.start()
    assert source.generation == 1

    frame1 = source.poll()
    assert frame1 is not None
    assert frame1.timestamp_ns == 10_000_000
    assert frame1.body is not None
    np.testing.assert_allclose(frame1.body["Hips"][0], [0.0, 0.0, 0.91], atol=1e-12)
    np.testing.assert_allclose(frame1.body["Spine"][0], [0.0, 0.0, 1.01], atol=1e-12)
    assert frame1.hands == {}
    assert "body" in frame1.component_timestamps
    assert "hands" not in frame1.component_timestamps

    # Command dispatch & generation tracking.
    assert source.send_command("N") is True
    assert source.generation == 1  # start capture does not reset generation
    assert source.send_command("C") is True
    assert source.generation == 2  # calibration bumps generation
    assert source.send_command("0") is True
    assert source.generation == 3
    assert source.send_command("O") is True
    assert source.generation == 4
    assert source.send_command("Z") is True
    assert source.generation == 5
    assert source.send_command("F") is True
    assert source.send_command("R") is True
    assert source.send_command("X") is False
    assert source.generation == 5

    frame2 = source.poll()
    assert frame2 is not None
    np.testing.assert_allclose(frame2.body["Hips"][0], [0.10, 0.05, 0.91], atol=1e-12)
    assert source.poll() is None  # EOF when loop_replay=False

    # Restarting increments generation again (reconnect behavior).
    source.start()
    assert source.generation == 6
    source.close()

    # Hands-only plan: body must be filtered out while hands pass through.
    hands_only_plan = AcquisitionPlan.from_input(("hands",))
    hands_source = PNLinkPollingSource(
        provider="jsonl",
        replay_path=replay_file,
        acquisition_plan=hands_only_plan,
    )
    with hands_source:
        hframe = hands_source.poll()
        assert hframe is not None
        assert hframe.body is None
        assert "left" in hframe.hands
        assert "hands" in hframe.component_timestamps
        assert "body" not in hframe.component_timestamps


def test_pnlink_sdk_provider_raises_clear_error_when_sdk_missing(monkeypatch, tmp_path):
    monkeypatch.delenv("PN_RP1_SDK_DIR", raising=False)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]

    source = PNLinkPollingSource(
        PNLinkNetworkConfig(
            local_ip="127.0.0.1",
            local_port=free_port,
            server_ip="127.0.0.2",
            server_port=8080,
        ),
        sdk_dir=tmp_path,  # empty dir missing mocap_api.py
        provider="sdk",
    )
    with pytest.raises(PNLinkSDKError, match="mocap_api.py"):
        source.start()


def test_pnlink_sdk_dir_precedence(monkeypatch, tmp_path):
    env_dir, explicit_dir = tmp_path / "env", tmp_path / "explicit"
    for directory in (env_dir, explicit_dir):
        directory.mkdir()
        (directory / "mocap_api.py").touch()

    monkeypatch.delenv("PN_RP1_SDK_DIR", raising=False)
    assert _resolve_sdk_dir(None) == DEFAULT_PN_RP1_SDK_DIR
    monkeypatch.setenv("PN_RP1_SDK_DIR", "")
    assert _resolve_sdk_dir("") == DEFAULT_PN_RP1_SDK_DIR
    monkeypatch.setenv("PN_RP1_SDK_DIR", str(env_dir))
    assert _resolve_sdk_dir(None) == env_dir
    assert _resolve_sdk_dir(explicit_dir) == explicit_dir


@pytest.mark.parametrize(
    "config_name",
    ["teleop_ros2_pnlink_28dof.yaml", "teleop_modular_pnlink_body_hands.yaml"],
)
def test_shipped_pnlink_configs_default_to_bundled_sdk(monkeypatch, config_name):
    monkeypatch.delenv("PN_RP1_SDK_DIR", raising=False)
    config = load_config(PROJECT_ROOT / "configs" / config_name)
    assert Path(config.pn["sdk_dir"]) == DEFAULT_PN_RP1_SDK_DIR


@pytest.mark.skipif(
    platform.system() != "Linux" or platform.machine() not in {"x86_64", "aarch64"},
    reason="bundled PN SDK ships Linux x86_64 and arm64 libraries only",
)
def test_pnlink_bundled_sdk_opens_and_polls_without_device(monkeypatch):
    monkeypatch.delenv("PN_RP1_SDK_DIR", raising=False)
    for name in ("mocap_api", "mocap_main_base"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]

    source = PNLinkPollingSource(
        PNLinkNetworkConfig(
            local_ip="127.0.0.1",
            local_port=free_port,
            server_ip="127.0.0.2",
            server_port=8080,
        ),
        provider="sdk",
    )
    try:
        source.start()
        assert Path(source._api.__file__).parent == DEFAULT_PN_RP1_SDK_DIR
        assert callable(source._app.queue_command)
        assert source.poll() is None
    finally:
        source.close()


# ---------------------------------------------------------------------------
# 4. PNMinkBodyRetargeter: inproc, SpawnLane, ExternalPythonLane
# ---------------------------------------------------------------------------


def test_pn_mink_inproc_tpose_motion_and_reset():
    pytest.importorskip("mink")
    pytest.importorskip("mujoco")

    tpose = _load_tpose_world(DEFAULT_PN_NEUTRAL_CALIBRATION)
    retargeter = PNMinkBodyRetargeter(
        calibration=DEFAULT_PN_NEUTRAL_CALIBRATION,
        robot_xml=DEFAULT_RP1_28DOF_ROBOT_XML,
        execution="inproc",
        dt=0.02,
    )
    try:
        q0 = retargeter.retarget(tpose, source_time_s=0.0)
        assert q0.shape == (35,)
        assert np.all(np.isfinite(q0))
        assert math.isclose(float(np.linalg.norm(q0[3:7])), 1.0, abs_tol=1e-6)
        assert retargeter.visualization_source() is not None
        assert retargeter.last_gmr_duration_ms is not None

        # Step through synthetic motion.
        q_motion = q0
        for i in range(1, 6):
            frame = _perturbed_motion_pose(tpose, phase=0.3 * i)
            q_motion = retargeter.retarget(frame, source_time_s=0.02 * i)
            assert q_motion.shape == (35,)
            assert np.all(np.isfinite(q_motion))
            assert math.isclose(float(np.linalg.norm(q_motion[3:7])), 1.0, abs_tol=1e-6)

        # on_tracking_lost resets continuity so re-evaluating tpose matches q0 exactly.
        retargeter.on_tracking_lost()
        q_after_reset = retargeter.retarget(tpose, source_time_s=0.0)
        np.testing.assert_allclose(q_after_reset, q0, atol=1e-6)
    finally:
        retargeter.close()


@pytest.mark.parametrize("execution", ["spawn", "external_python"])
def test_pn_mink_out_of_process_lanes_match_inproc(execution):
    pytest.importorskip("mink")
    pytest.importorskip("mujoco")

    tpose = _load_tpose_world(DEFAULT_PN_CALIBRATION)
    motion1 = _perturbed_motion_pose(tpose, phase=0.4)
    motion2 = _perturbed_motion_pose(tpose, phase=0.8)

    inproc = PNMinkBodyRetargeter(
        calibration=DEFAULT_PN_CALIBRATION,
        robot_xml=DEFAULT_RP1_28DOF_ROBOT_XML,
        execution="inproc",
        dt=0.02,
    )
    remote = PNMinkBodyRetargeter(
        calibration=DEFAULT_PN_CALIBRATION,
        robot_xml=DEFAULT_RP1_28DOF_ROBOT_XML,
        execution=execution,
        python=sys.executable if execution == "external_python" else None,
        dt=0.02,
        timeout_ms=5000.0,
        startup_timeout_ms=30000.0,
    )
    try:
        q_in_0 = inproc.retarget(tpose, source_time_s=0.0)
        q_rem_0 = remote.retarget(tpose, source_time_s=0.0)
        assert q_rem_0.shape == (35,)
        assert np.all(np.isfinite(q_rem_0))
        np.testing.assert_allclose(q_rem_0, q_in_0, atol=1e-6)

        q_in_1 = inproc.retarget(motion1, source_time_s=0.02)
        q_rem_1 = remote.retarget(motion1, source_time_s=0.02)
        np.testing.assert_allclose(q_rem_1, q_in_1, atol=1e-6)

        q_in_2 = inproc.retarget(motion2, source_time_s=0.04)
        q_rem_2 = remote.retarget(motion2, source_time_s=0.04)
        np.testing.assert_allclose(q_rem_2, q_in_2, atol=1e-6)

        # Verify reset propagation across binary IPC lane.
        inproc.on_tracking_lost()
        remote.on_tracking_lost()
        q_in_reset = inproc.retarget(tpose, source_time_s=0.0)
        q_rem_reset = remote.retarget(tpose, source_time_s=0.0)
        np.testing.assert_allclose(q_rem_reset, q_in_reset, atol=1e-6)
    finally:
        inproc.close()
        remote.close()


# ---------------------------------------------------------------------------
# 5. PassthroughBodyRetargeter & Config Validation
# ---------------------------------------------------------------------------


def test_passthrough_body_retargeter_bypasses_ik():
    backend = PassthroughBodyRetargeter(joint_count=28)
    q = backend.retarget({"Hips": ([0.1, 0.2, 0.9], [1.0, 0.0, 0.0, 0.0])})
    assert q.shape == (35,)
    assert np.all(np.isfinite(q))
    np.testing.assert_allclose(q[:3], [0.1, 0.2, 0.9])
    np.testing.assert_allclose(q[3:7], [1.0, 0.0, 0.0, 0.0])
    np.testing.assert_allclose(q[7:], np.zeros(28))
    assert backend.scaled_human_poses({}) is None
    assert backend.visualization_source() is None
    backend.on_tracking_lost()
    backend.close()


def test_config_validation_for_pnlink_pn_mink_and_none():
    cfg_pn = TeleopConfig(
        source="pnlink",
        rate_hz=100.0,
        components=("body",),
        processors=("rp1_body",),
        processor_options={
            "rp1_body": {
                "retargeter": "pn_mink",
                "joint_count": 28,
                "pn_mink": {"execution": "inproc"},
            }
        },
        pn={"provider": "sdk", "local_ip": "10.42.0.101"},
    )
    assert cfg_pn.source == "pnlink"
    assert resolve_retargeter("rp1_body", cfg_pn.processor_options["rp1_body"]) == "pn_mink"
    procs = build_processors(cfg_pn)
    assert len(procs) == 1
    assert isinstance(procs[0], RP1BodyProcessor)
    assert isinstance(procs[0]._backend, PNMinkBodyRetargeter)

    cfg_none = TeleopConfig(
        source="pnlink",
        components=("body",),
        processors=("rp1_body",),
        processor_options={"rp1_body": {"retargeter": "none", "joint_count": 28}},
    )
    assert resolve_retargeter("rp1_body", cfg_none.processor_options["rp1_body"]) == "none"
    none_procs = build_processors(cfg_none)
    assert isinstance(none_procs[0]._backend, PassthroughBodyRetargeter)

    with pytest.raises(TeleopValidationError, match="input.source"):
        TeleopConfig(source="optitrack", processors=())

    with pytest.raises(TeleopValidationError, match="pn_mink.execution"):
        validate_pn_mink_options({"pn_mink": {"execution": "docker"}})

    with pytest.raises(TeleopValidationError, match="pn_mink.python"):
        validate_pn_mink_options({"pn_mink": {"execution": "external_python"}})

    with pytest.raises(TeleopValidationError, match="replay_path"):
        TeleopConfig(source="pnlink", processors=(), pn={"provider": "jsonl"})


def test_load_teleop_ros2_pnlink_28dof_yaml():
    yaml_path = PROJECT_ROOT / "configs" / "teleop_ros2_pnlink_28dof.yaml"
    assert yaml_path.is_file()
    peeked = inspect_yaml_body_retarget(yaml_path)
    assert peeked["processor"] == "rp1_body"
    assert peeked["kind"] == "pn_mink"
    assert peeked["pn_mink"]["execution"] == "spawn"

    config = load_config(yaml_path)
    assert config.source == "pnlink"
    assert config.rate_hz == 100.0
    assert config.supervision["enabled"] is True
    assert config.supervision.get("publish_mode", "fixed_rate") == "fixed_rate"
    assert config.deploy["enabled"] is True
    assert config.deploy["transition_steps"] == 100
    assert config.deploy["source_timeout_ms"] == config.supervision["stale_after_ms"]
    # Same height correction as the legacy rp_teleop pn.yaml root_z_offset_m.
    assert config.deploy["publish_root_height_offset"] == -0.02
    assert config.supervision["output_rate_hz"] == 50.0
    assert config.processor_options["rp1_body"]["retargeter"] == "pn_mink"
    assert Path(config.processor_options["rp1_body"]["pn_mink"]["calibration"]).is_file()
    assert Path(config.processor_options["rp1_body"]["robot_xml"]).is_file()

    processors = build_processors(config)
    assert len(processors) == 1
    assert isinstance(processors[0]._backend, PNMinkBodyRetargeter)
    assert processors[0]._backend.execution == "spawn"


# ---------------------------------------------------------------------------
# 6. Adversarial checks: NaN/Inf recovery, lane cleanup, end-to-end pipeline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("execution", ["inproc", "spawn"])
def test_pn_mink_rejects_nan_inf_and_recovers_cleanly(execution):
    pytest.importorskip("mink")
    pytest.importorskip("mujoco")

    tpose = _load_tpose_world(DEFAULT_PN_NEUTRAL_CALIBRATION)
    retargeter = PNMinkBodyRetargeter(
        calibration=DEFAULT_PN_NEUTRAL_CALIBRATION,
        robot_xml=DEFAULT_RP1_28DOF_ROBOT_XML,
        execution=execution,
        dt=0.02,
        timeout_ms=5000.0,
    )
    try:
        q0 = retargeter.retarget(tpose, source_time_s=0.0)
        assert q0.shape == (35,) and np.all(np.isfinite(q0))

        # NaN position must fail cleanly without corrupting solver state.
        bad_pos = {k: [v[0].copy(), v[1].copy()] for k, v in tpose.items()}
        bad_pos["LeftHand"][0][0] = float("nan")
        with pytest.raises(ValueError, match="finite"):
            retargeter.retarget(bad_pos, source_time_s=0.02)

        # Inf quaternion must fail cleanly.
        bad_quat = {k: [v[0].copy(), v[1].copy()] for k, v in tpose.items()}
        bad_quat["Hips"][1][0] = float("inf")
        with pytest.raises(ValueError, match="finite"):
            retargeter.retarget(bad_quat, source_time_s=0.02)

        # Zero-norm quaternion must fail cleanly.
        zero_quat = {k: [v[0].copy(), v[1].copy()] for k, v in tpose.items()}
        zero_quat["Hips"][1][:] = 0.0
        with pytest.raises(ValueError, match="zero quaternion"):
            retargeter.retarget(zero_quat, source_time_s=0.02)

        # Non-finite source_time_s must fail cleanly before IPC.
        with pytest.raises(ValueError, match="finite"):
            retargeter.retarget(tpose, source_time_s=float("nan"))

        # Subsequent valid frame still succeeds cleanly.
        q1 = retargeter.retarget(_perturbed_motion_pose(tpose, phase=0.2), source_time_s=0.02)
        assert q1.shape == (35,) and np.all(np.isfinite(q1))
    finally:
        retargeter.close()
        assert retargeter._lane is None
        retargeter.close()  # idempotent


def test_pnlink_end_to_end_pipeline_via_runner(tmp_path):
    pytest.importorskip("mink")
    pytest.importorskip("mujoco")

    from roboparty_teleop.runner import UnifiedTeleopRunner

    tpose = _load_tpose_world(DEFAULT_PN_NEUTRAL_CALIBRATION)
    replay_file = tmp_path / "pn_world_replay.jsonl"
    replay_line = {
        "timestamp_ns": 100_000_000,
        "world_poses": {
            name: [pose[0].tolist(), pose[1].tolist()]
            for name, pose in tpose.items()
        },
    }
    replay_file.write_text(json.dumps(replay_line) + "\n", encoding="utf-8")

    config = TeleopConfig(
        source="pnlink",
        rate_hz=50.0,
        components=("body",),
        processors=("rp1_body",),
        processor_options={
            "rp1_body": {
                "retargeter": "pn_mink",
                "joint_count": 28,
                "align_pelvis_xy_yaw": False,
                "height_strategy": "none",
                "robot_xml": str(DEFAULT_RP1_28DOF_ROBOT_XML),
                "pn_mink": {
                    "calibration": str(DEFAULT_PN_NEUTRAL_CALIBRATION),
                    "execution": "inproc",
                    "dt": 0.02,
                },
            }
        },
        pn={"provider": "jsonl", "replay_path": str(replay_file)},
    )
    runner = UnifiedTeleopRunner(config)
    source = runner._build_polling_source()
    try:
        source.start()
        raw_frame = source.poll()
        assert raw_frame is not None
        references = runner.pipeline.handle_source_frame(raw_frame)
        assert len(references) == 1
        ref = references[0]
        assert ref.processor == "rp1_body"
        assert len(ref.joint_position) == 28
        assert len(ref.root_position) == 3
        assert len(ref.root_orientation) == 4
        assert np.all(np.isfinite(ref.joint_position))
    finally:
        source.close()
        for proc in runner._processors:
            proc.close()


def test_pnlink_send_command_uses_vendor_queue_command():
    class FakeEnum:
        CommandCalibrateMotion = 42

    class FakeAPI:
        EMCPCommand = FakeEnum

    class FakeApp:
        def __init__(self):
            self.queued = []

        def queue_command(self, cmd):
            self.queued.append(cmd)

    source = PNLinkPollingSource(provider="sdk")
    source._api = FakeAPI()
    source._app = FakeApp()
    assert source.send_command("C") is True
    assert source._app.queued == [42]
    assert source.generation == 1


def test_pn_command_reports_only_successful_dispatches():
    from types import SimpleNamespace

    source = PNLinkPollingSource(provider="sdk")
    assert not source.send_command("C")  # runner may still be opening the SDK
    source._api = SimpleNamespace(EMCPCommand=SimpleNamespace(CommandCalibrateMotion=42))
    source._app = SimpleNamespace()
    assert not source.send_command("C")

    def fail(cmd):
        raise RuntimeError("queue failed")

    source._app.queue_command = fail
    with pytest.raises(RuntimeError, match="queue failed"):
        source.send_command("C")
    assert source.generation == 0
    assert not source.command_history
