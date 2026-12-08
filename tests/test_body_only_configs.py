from pathlib import Path

from roboparty_teleop.config import load_config
from roboparty_teleop.contract import TeleopValidationError
from roboparty_teleop.config import TeleopConfig
from roboparty_teleop.paths import (
    DEFAULT_RP1_GMR_IK_CONFIG,
    DEFAULT_RP1_ROBOT_XML,
    DEFAULT_RP1_VISUALIZATION_CONFIG,
)
from roboparty_teleop.processors.rp1_fk import RP1_24DOF_BODY_NAMES, RP1_24DOF_JOINT_NAMES
from roboparty_teleop.visualization.config import load_robot_visualization_config
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _set_config_environment(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_ROBOT_XML", "/tmp/rp1.xml")
    monkeypatch.setenv("RP1_GMR_IK_CONFIG", "/tmp/xrobot_to_rp1.json")
    monkeypatch.setenv("RP1_ZMQ_ENDPOINT", "tcp://*:28701")
    monkeypatch.setenv("RP1_VISUALIZATION_CONFIG", "/tmp/rp1_visualization.yaml")


def test_ros2_launch_config_is_rp1_body_only(monkeypatch):
    _set_config_environment(monkeypatch)
    config = load_config(PROJECT_ROOT / "configs/teleop_ros2.yaml")
    # Controllers are sampled only for the post-loss right-A recovery gate.
    assert config.components == ("body", "controllers")
    assert config.processors == ("rp1_gmr",)
    assert config.command_gate == "always"
    assert config.supervision == {
        "enabled": True,
        "output_rate_hz": 50.0,
        "delayed_after_ms": 100.0,
        "stale_after_ms": 200.0,
        "rate_window_s": 1.0,
        "stale_action": "stop",
    }
    assert config.visualization["enabled"] is True
    assert config.visualization["robot_config"] == "/tmp/rp1_visualization.yaml"
    assert config.processor_options["rp1_gmr"]["build_fk_reference"] is True
    assert config.processor_options["rp1_gmr"]["retargeter"] == "gmr"
    assert config.outputs == ({
        "type": "ros2_float_array",
        "processor": "rp1_gmr",
        "topic": "/tracking/current_reference",
        "qos": "best_effort_latest",
    },)


def test_zmq_launch_config_is_rp1_body_only(monkeypatch):
    _set_config_environment(monkeypatch)
    config = load_config(PROJECT_ROOT / "configs/teleop_zmq.yaml")
    # The ZMQ payload remains body/GMR-only; controllers are not transmitted.
    assert config.components == ("body", "controllers")
    assert config.processors == ("rp1_gmr",)
    assert config.command_gate == "always"
    assert config.supervision["enabled"] is True
    assert config.supervision["stale_action"] == "stop"
    assert config.supervision["stale_after_ms"] == 200.0
    assert config.visualization["enabled"] is True
    assert config.outputs == ({
        "type": "sim2real_zmq",
        "processor": "rp1_gmr",
        "endpoint": "tcp://*:28701",
        "bind": True,
    },)
    assert config.processor_options["rp1_gmr"]["build_fk_reference"] is True
    assert config.processor_options["rp1_gmr"]["retargeter"] == "gmr"


def test_zmq_soma_launch_config_selects_hhtools(monkeypatch):
    _set_config_environment(monkeypatch)
    monkeypatch.setenv("HHTOOLS_PYTHON", "/tmp/hhtools/bin/python")
    monkeypatch.setenv("RP1_SOMA_CALIBRATION", "/tmp/retarget_calibration_pico.yaml")
    config = load_config(PROJECT_ROOT / "configs/teleop_zmq_soma.yaml")
    options = config.processor_options["rp1_gmr"]
    assert config.processors == ("rp1_gmr",)
    assert options["retargeter"] == "soma"
    assert options["soma"] == {
        "robot": "rp1",
        "calibration": "/tmp/retarget_calibration_pico.yaml",
        "calibration_reference": "smpl",
        "rest_pose": "bind",
        "python": "/tmp/hhtools/bin/python",
        "apply_feet_stabilizer": False,
        "clip_floor_snap": False,
        "foot_clamp_anti_float": False,
        "foot_clamp_anti_penetration": False,
        "persist_ik_solver": True,
    }
    assert "ik_config" not in options
    assert config.outputs == ({
        "type": "sim2real_zmq",
        "processor": "rp1_gmr",
        "endpoint": "tcp://*:28701",
        "bind": True,
    },)
    assert config.supervision["enabled"] is True
    assert config.visualization["enabled"] is True


def test_launch_configs_default_to_repo_assets(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_ZMQ_ENDPOINT", "tcp://*:28701")
    for key in (
        "TELEOP_ASSETS",
        "RP1_ROBOT_XML",
        "RP1_GMR_IK_CONFIG",
        "RP1_VISUALIZATION_CONFIG",
    ):
        monkeypatch.delenv(key, raising=False)

    zmq = load_config(PROJECT_ROOT / "configs/teleop_zmq.yaml")
    assert Path(zmq.processor_options["rp1_gmr"]["robot_xml"]) == DEFAULT_RP1_ROBOT_XML
    assert Path(zmq.processor_options["rp1_gmr"]["ik_config"]) == DEFAULT_RP1_GMR_IK_CONFIG
    assert Path(zmq.visualization["robot_config"]) == DEFAULT_RP1_VISUALIZATION_CONFIG
    assert DEFAULT_RP1_ROBOT_XML.is_file()
    assert DEFAULT_RP1_GMR_IK_CONFIG.is_file()

    visualization = load_robot_visualization_config(DEFAULT_RP1_VISUALIZATION_CONFIG)
    assert visualization.mjcf_path == DEFAULT_RP1_ROBOT_XML.resolve()


def test_teleop_mjcf_declares_canonical_rp1_names():
    xml = DEFAULT_RP1_ROBOT_XML.read_text(encoding="utf-8")
    for name in RP1_24DOF_JOINT_NAMES:
        assert f'name="{name}"' in xml
    for name in RP1_24DOF_BODY_NAMES:
        assert f'name="{name}"' in xml


def test_dual_arm_config_matches_roboparty_ros2_contract(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("ROBOPARTY_XR_REPO", "/tmp/roboparty_xr_teleop")
    config = load_config(PROJECT_ROOT / "configs/teleop_dual_arm_ros2.yaml")
    assert config.components == ("head", "controllers")
    assert config.processors == ("roboparty_arm_ik",)
    assert config.command_gate == "controller"
    assert config.processor_options["roboparty_arm_ik"]["wrist_source"] == "controller"
    assert config.body_input == {
        "pose": False,
        "velocity": False,
        "acceleration": False,
    }
    assert config.outputs == ({
        "type": "ros2_joint_state",
        "processor": "roboparty_arm_ik",
        "topic": "/joint_ref_states",
        "qos": 10,
    },)


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"components": ("body",)}, "body and controllers"),
        ({"freshness_timeout_ms": 100.0}, "cannot exceed"),
    ],
)
def test_supervision_rejects_unsafe_recovery_configuration(overrides, message):
    values = {
        "components": ("body", "controllers"),
        "processors": ("rp1_gmr",),
        "processor_options": {
            "rp1_gmr": {
                "robot_xml": "/tmp/rp1.xml",
                "ik_config": "/tmp/xrobot_to_rp1.json",
            }
        },
        "command_gate": "always",
        "freshness_timeout_ms": 200.0,
        "supervision": {
            "enabled": True,
            "delayed_after_ms": 100,
            "stale_after_ms": 150,
        },
    }
    values.update(overrides)
    with pytest.raises(TeleopValidationError, match=message):
        TeleopConfig(**values)


def test_body_input_defaults_preserve_body_source_behavior():
    config = TeleopConfig(processors=(), components=("body",))
    assert config.body_input == {
        "pose": True,
        "velocity": True,
        "acceleration": True,
    }

    no_body = TeleopConfig(processors=(), components=("controllers",))
    assert no_body.body_input == {
        "pose": False,
        "velocity": False,
        "acceleration": False,
    }


def test_load_config_parses_body_input_options(tmp_path):
    path = tmp_path / "teleop.yaml"
    path.write_text(
        """
input:
  components: [body]
  body:
    pose: true
    velocity: false
    acceleration: "true"
processing:
  processors: []
""",
        encoding="utf-8",
    )

    assert load_config(path).body_input == {
        "pose": True,
        "velocity": False,
        "acceleration": True,
    }


def test_partial_body_input_defaults_derivatives_to_disabled():
    config = TeleopConfig(
        processors=(),
        components=("body",),
        body_input={"pose": True},
    )
    assert config.body_input == {
        "pose": True,
        "velocity": False,
        "acceleration": False,
    }


def test_explicit_null_body_input_uses_safe_partial_defaults(tmp_path):
    path = tmp_path / "teleop.yaml"
    path.write_text(
        """
input:
  components: [body]
  body:
processing:
  processors: []
""",
        encoding="utf-8",
    )

    assert load_config(path).body_input == {
        "pose": True,
        "velocity": False,
        "acceleration": False,
    }


def test_load_config_expands_false_body_input_environment_value(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("XR_BODY_VELOCITY", "false")
    path = tmp_path / "teleop.yaml"
    path.write_text(
        """
input:
  components: [body]
  body:
    pose: true
    velocity: "${XR_BODY_VELOCITY}"
processing:
  processors: []
""",
        encoding="utf-8",
    )

    assert load_config(path).body_input == {
        "pose": True,
        "velocity": False,
        "acceleration": False,
    }


@pytest.mark.parametrize(
    "body_input, components, message",
    [
        ({"pose": False}, ("body",), "requires input.body.pose"),
        ({"velocity": True}, ("controllers",), "require body in input.components"),
        ({"veloctiy": False}, ("body",), "unsupported input.body options"),
        ({"velocity": 0}, ("body",), "must be true or false"),
        (False, ("body",), "input.body must be a mapping"),
    ],
)
def test_body_input_rejects_invalid_options(body_input, components, message):
    with pytest.raises(TeleopValidationError, match=message):
        TeleopConfig(
            processors=(),
            components=components,
            body_input=body_input,
        )
