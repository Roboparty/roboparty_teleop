from pathlib import Path

import pytest

from roboparty_teleop.config import (
    TeleopConfig,
    TeleopValidationError,
    inspect_yaml_body_retarget,
    load_config,
    resolve_retargeter,
)
from roboparty_teleop.paths import DEFAULT_RP1_28DOF_VISUALIZATION_CONFIG
from roboparty_teleop.processors.rp1_fk import RP1_28DOF_JOINT_NAMES
from roboparty_teleop.runner import UnifiedTeleopRunner
from roboparty_teleop.visualization.config import load_robot_visualization_config


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_CONFIG = PROJECT_ROOT / "configs/rp1_deploy/teleop_ros2_28dof.yaml"
SOMA_DEPLOY_CONFIG = PROJECT_ROOT / "configs/rp1_deploy/teleop_ros2_soma_28dof.yaml"
GMR_ASSETS = {
    "robot_xml": "/tmp/rp1.xml",
    "ik_config": "/tmp/xrobot_to_rp1.json",
    "joint_count": 28,
}
IDLE_ROOT = (0.0, 0.0, 0.78)
IDLE_QUAT = (1.0, 0.0, 0.0, 0.0)
IDLE_JOINTS = (
    -0.1, 0.0, 0.0, -0.3, -0.2, 0.0,
    0.1, 0.0, 0.0, 0.3, -0.2, 0.0,
    0.0, 0.0,
    0.2, 0.2, 0.0, -1.2, 0.0, 0.0, 0.0,
    -0.2, -0.2, 0.0, 1.2, 0.0, 0.0, 0.0,
)


def _set_config_environment(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")


def _deploy_options(**overrides):
    values = {
        "enabled": True,
        "idle_root_position": list(IDLE_ROOT),
        "idle_root_orientation": list(IDLE_QUAT),
        "idle_joint_position": list(IDLE_JOINTS),
        "transition_steps": 100,
        "source_timeout_ms": 1000,
        "services": False,
    }
    values.update(overrides)
    return values


def _valid_deploy_values(**overrides):
    values = {
        "components": ("body", "controllers"),
        "processors": ("rp1_gmr",),
        "processor_options": {"rp1_gmr": dict(GMR_ASSETS)},
        "outputs": (
            {
                "type": "ros2_float_array",
                "processor": "rp1_gmr",
                "topic": "/tracking/current_reference",
                "qos": "reliable_history_21",
            },
        ),
        "command_gate": "always",
        "supervision": {
            "enabled": True,
            "output_rate_hz": 50,
            "delayed_after_ms": 100,
            "stale_after_ms": 200,
        },
        "deploy": _deploy_options(),
    }
    values.update(overrides)
    return values


def test_generic_ros2_28dof_does_not_enable_deploy(monkeypatch):
    _set_config_environment(monkeypatch)
    config = load_config(PROJECT_ROOT / "configs/teleop_ros2_28dof.yaml")
    assert config.deploy == {"enabled": False}
    assert config.outputs[0]["qos"] == "best_effort_latest"


def test_deploy_yaml_matches_inference_35d_contract(monkeypatch):
    _set_config_environment(monkeypatch)
    config = load_config(DEPLOY_CONFIG)
    visualization = load_robot_visualization_config(DEFAULT_RP1_28DOF_VISUALIZATION_CONFIG)

    assert config.retarget is True
    assert config.processors == ("rp1_gmr",)
    assert config.processor_options["rp1_gmr"]["joint_count"] == 28
    assert config.outputs == (
        {
            "type": "ros2_float_array",
            "processor": "rp1_gmr",
            "topic": "/tracking/current_reference",
            "qos": "reliable_history_21",
        },
    )
    assert config.supervision["enabled"] is True
    assert config.supervision["output_rate_hz"] == 50.0
    assert config.pico_topics["enabled"] is True
    assert visualization.joint_names == RP1_28DOF_JOINT_NAMES
    assert len(visualization.joint_names) == 28

    deploy = config.deploy
    assert deploy["enabled"] is True
    assert deploy["idle_root_position"] == IDLE_ROOT
    assert deploy["idle_root_orientation"] == IDLE_QUAT
    assert deploy["idle_joint_position"] == IDLE_JOINTS
    assert len(deploy["idle_joint_position"]) == 28
    assert 3 + 4 + len(deploy["idle_joint_position"]) == 35
    expected_offsets = [0.0] * 28
    expected_offsets[RP1_28DOF_JOINT_NAMES.index("left_hip_pitch_joint")] = -0.1
    expected_offsets[RP1_28DOF_JOINT_NAMES.index("right_hip_pitch_joint")] = 0.1
    assert deploy["publish_joint_offsets"] == tuple(expected_offsets)
    assert deploy["publish_root_height_offset"] == -0.15
    assert deploy["publish_root_pitch_offset"] == -0.1
    assert deploy["transition_steps"] == 100
    assert deploy["source_timeout_ms"] == 1000.0
    assert deploy["services"] is True
    assert deploy["start_service"] == "start_teleop"
    assert deploy["stop_service"] == "stop_teleop"


def test_soma_deploy_yaml_keeps_inference_contract(monkeypatch):
    _set_config_environment(monkeypatch)
    monkeypatch.setenv("HHTOOLS_PYTHON", "/tmp/hhtools/bin/python")
    monkeypatch.setenv("RP1_SOMA_CALIBRATION", "/tmp/retarget_calibration_pico.yaml")
    config = load_config(SOMA_DEPLOY_CONFIG)
    options = config.processor_options["rp1_gmr"]

    assert resolve_retargeter("rp1_gmr", options) == "soma"
    assert inspect_yaml_body_retarget(SOMA_DEPLOY_CONFIG)["kind"] == "soma"
    assert options["joint_count"] == 28
    assert "ik_config" not in options
    assert options["soma"]["persist_ik_solver"] is True
    assert config.outputs == (
        {
            "type": "ros2_float_array",
            "processor": "rp1_gmr",
            "topic": "/tracking/current_reference",
            "qos": "reliable_history_21",
        },
    )
    assert config.pico_topics["enabled"] is True
    assert config.deploy["enabled"] is True
    assert config.deploy["idle_joint_position"] == IDLE_JOINTS
    assert config.deploy["services"] is True
    assert config.deploy["start_service"] == "start_teleop"
    assert config.deploy["stop_service"] == "stop_teleop"


def test_deploy_body_input_is_pose_only(monkeypatch):
    _set_config_environment(monkeypatch)
    assert load_config(DEPLOY_CONFIG).body_input == {
        "pose": True,
        "velocity": False,
        "acceleration": False,
    }


def test_runner_wires_deploy_policy_and_keeps_buttons_off_supervisor():
    config = TeleopConfig(**_valid_deploy_values())
    runner = UnifiedTeleopRunner(config)
    worker = runner._supervisor_worker
    assert worker is not None
    assert worker.deploy_policy is not None
    assert worker.deploy_services is None
    assert worker.deploy_policy.processor == "rp1_gmr"
    assert worker.deploy_policy._publish_joint_offsets == [0.0] * 28
    assert worker.deploy_policy._publish_root_pitch_offset == 0.0
    assert worker.deploy_policy._publish_root_height_offset == 0.0
    worker.observe_buttons(right_primary=False, right_secondary=False, left_primary=False)
    worker.observe_buttons(right_primary=False, right_secondary=False, left_primary=True)
    assert runner._supervisor_worker.supervisor.health_snapshot().state.value != "manual_stop"


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"deploy": _deploy_options(), "supervision": {"enabled": False}}, "supervision.enabled"),
        (
            {
                "outputs": (
                    {
                        "type": "ros2_float_array",
                        "processor": "rp1_gmr",
                        "topic": "/tracking/current_reference",
                        "qos": "best_effort_latest",
                    },
                )
            },
            "reliable_history_21",
        ),
        ({"deploy": _deploy_options(idle_joint_position=[0.0] * 10)}, "24 or 28"),
        (
            {"deploy": _deploy_options(publish_joint_offsets={"not_a_joint": 0.05})},
            "publish_joint_offsets",
        ),
        (
            {"deploy": _deploy_options(publish_root_pitch_offset=float("nan"))},
            "publish_root_pitch_offset",
        ),
        (
            {"deploy": _deploy_options(publish_root_height_offset=float("nan"))},
            "publish_root_height_offset",
        ),
        ({"deploy": _deploy_options(unknown=True)}, "unsupported deploy"),
    ],
)
def test_deploy_config_rejects_unsafe_combinations(overrides, message):
    values = _valid_deploy_values()
    values.update(overrides)
    with pytest.raises(TeleopValidationError, match=message):
        TeleopConfig(**values)
