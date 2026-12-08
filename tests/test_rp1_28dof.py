import json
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
from roboparty_teleop.paths import (
    DEFAULT_RP1_28DOF_GMR_IK_CONFIG,
    DEFAULT_RP1_28DOF_ROBOT_XML,
    DEFAULT_RP1_28DOF_VISUALIZATION_CONFIG,
)
from roboparty_teleop.processors.rp1_fk import (
    RP1_24DOF_JOINT_NAMES,
    RP1_28DOF_BODY_NAMES,
    RP1_28DOF_JOINT_NAMES,
    resolve_rp1_layout,
)
from roboparty_teleop.runtime.hhtools_worker import _remap_qpos
from roboparty_teleop.visualization.config import load_robot_visualization_config


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_resolve_rp1_layout_selects_28_from_count_or_robot_name():
    joints, bodies = resolve_rp1_layout(joint_count=28)
    assert joints == RP1_28DOF_JOINT_NAMES
    assert bodies == RP1_28DOF_BODY_NAMES
    assert "left_wrist_yaw_joint" in joints
    assert "left_wrist_pitch_joint" in joints
    named, _ = resolve_rp1_layout(target_robot="rp1_3_28dof")
    assert named == RP1_28DOF_JOINT_NAMES
    default, _ = resolve_rp1_layout()
    assert default == RP1_24DOF_JOINT_NAMES


def test_zmq_28dof_gmr_and_soma_configs(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_ZMQ_ENDPOINT", "tcp://*:28701")
    monkeypatch.setenv("HHTOOLS_PYTHON", "/tmp/hhtools/bin/python")
    monkeypatch.setenv("RP1_SOMA_CALIBRATION", "/tmp/retarget_calibration_pico.yaml")

    gmr = load_config(PROJECT_ROOT / "configs/teleop_zmq_28dof.yaml")
    assert gmr.components == ("body", "controllers", "hands")
    assert gmr.body_input == {
        "pose": True,
        "velocity": False,
        "acceleration": False,
    }
    assert gmr.retarget is True
    assert gmr.pico_topics["enabled"] is True
    assert gmr.pico_topics["required"] is False
    assert gmr.processor_options["rp1_gmr"]["retargeter"] == "gmr"

    named = load_config(PROJECT_ROOT / "configs/teleop_zmq_gmr_hands.yaml")
    assert named.components == ("body", "controllers", "hands")
    assert named.retarget is True
    assert named.pico_topics["enabled"] is True
    assert named.pico_topics["required"] is False
    assert named.processor_options["rp1_gmr"]["retargeter"] == "gmr"
    assert named.processor_options["rp1_gmr"]["joint_count"] == 28
    assert named.outputs[0]["type"] == "sim2real_zmq"
    assert named.visualization["enabled"] is True
    assert Path(named.visualization["robot_config"]) == DEFAULT_RP1_28DOF_VISUALIZATION_CONFIG
    assert gmr.processor_options["rp1_gmr"]["joint_count"] == 28
    assert gmr.processor_options["rp1_gmr"]["target_robot"] == "rp1_3_28dof"
    assert Path(gmr.processor_options["rp1_gmr"]["ik_config"]) == DEFAULT_RP1_28DOF_GMR_IK_CONFIG
    assert Path(gmr.processor_options["rp1_gmr"]["robot_xml"]) == DEFAULT_RP1_28DOF_ROBOT_XML
    assert Path(gmr.visualization["robot_config"]) == DEFAULT_RP1_28DOF_VISUALIZATION_CONFIG

    ros2 = load_config(PROJECT_ROOT / "configs/teleop_ros2_28dof.yaml")
    assert ros2.components == ("body", "controllers", "hands")
    assert ros2.body_input == gmr.body_input
    assert ros2.retarget is True
    assert ros2.pico_topics["enabled"] is True
    assert ros2.pico_topics["required"] is False
    assert ros2.processor_options["rp1_gmr"]["retargeter"] == "gmr"
    assert ros2.deploy == {"enabled": False}

    soma = load_config(PROJECT_ROOT / "configs/teleop_zmq_soma_28dof.yaml")
    assert resolve_retargeter("rp1_gmr", soma.processor_options["rp1_gmr"]) == "soma"
    assert soma.processor_options["rp1_gmr"]["joint_count"] == 28
    assert soma.processor_options["rp1_gmr"]["soma"]["clip_floor_snap"] is False
    assert soma.processor_options["rp1_gmr"]["soma"]["foot_clamp_anti_float"] is False
    assert soma.processor_options["rp1_gmr"]["soma"]["foot_clamp_anti_penetration"] is False
    assert soma.processor_options["rp1_gmr"]["soma"]["persist_ik_solver"] is True
    assert inspect_yaml_body_retarget(PROJECT_ROOT / "configs/teleop_zmq_soma_28dof.yaml")["kind"] == "soma"


def test_unknown_pico_topics_option_is_rejected():
    with pytest.raises(TeleopValidationError, match="pico_topics"):
        TeleopConfig(processors=(), pico_topics={"enabled": True, "viewer_port": 8081})


def test_28dof_gmr_ik_table_binds_wrist_yaw():
    data = json.loads(DEFAULT_RP1_28DOF_GMR_IK_CONFIG.read_text(encoding="utf-8"))
    assert "left_wrist_yaw_link" in data["ik_match_table1"]
    assert "right_wrist_yaw_link" in data["ik_match_table1"]
    assert data["ik_match_table1"]["left_wrist_yaw_link"][0] == "Left_Wrist"
    assert data["ik_match_table1"]["right_wrist_yaw_link"][0] == "Right_Wrist"


def test_28dof_teleop_mjcf_declares_canonical_names():
    xml = DEFAULT_RP1_28DOF_ROBOT_XML.read_text(encoding="utf-8")
    for name in RP1_28DOF_JOINT_NAMES:
        assert f'name="{name}"' in xml
    for name in RP1_28DOF_BODY_NAMES:
        assert f'name="{name}"' in xml


def test_28dof_visualization_config_matches_layout():
    config = load_robot_visualization_config(DEFAULT_RP1_28DOF_VISUALIZATION_CONFIG)
    assert config.joint_names == RP1_28DOF_JOINT_NAMES
    assert config.body_names == RP1_28DOF_BODY_NAMES
    assert config.mjcf_path == DEFAULT_RP1_28DOF_ROBOT_XML.resolve()
    assert config.layers.pico_hands is True
    assert config.layers.normalized_body is True
    assert config.layers.scaled_body is True
    assert config.layers.robot_reference is True


def test_worker_remaps_28dof_by_name():
    reversed_names = tuple(reversed(RP1_28DOF_JOINT_NAMES))
    values = np.arange(len(reversed_names), dtype=np.float64)
    row = np.concatenate(([1.0, 2.0, 3.0, 0.0, 0.0, 0.0, 1.0], values))
    qpos = np.asarray(_remap_qpos(row, reversed_names, output_joint_names=RP1_28DOF_JOINT_NAMES))
    assert qpos.shape == (35,)
    np.testing.assert_allclose(qpos[3:7], [1.0, 0.0, 0.0, 0.0])
    np.testing.assert_allclose(qpos[7:], np.arange(28)[::-1])
