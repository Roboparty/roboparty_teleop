from pathlib import Path

import pytest

from unified_teleop.config import (
    TeleopConfig,
    TeleopValidationError,
    inspect_yaml_body_retarget,
    load_config,
    resolve_retargeter,
)
from unified_teleop.runner import build_processors
from unified_teleop.processors import GMRBodyRetargeter, RP1BodyProcessor, SomaBodyRetargeter


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GMR_ASSETS = {
    "robot_xml": "/tmp/rp1.xml",
    "ik_config": "/tmp/xrobot_to_rp1.json",
}


def _soma_options(**overrides):
    values = {
        "robot": "rp1",
        "calibration": "/tmp/retarget_calibration_pico.yaml",
        "python": "/tmp/hhtools/bin/python",
    }
    values.update(overrides)
    return values


def test_default_launch_yaml_stays_gmr(monkeypatch):
    monkeypatch.setenv("XR_SOURCE_MODE", "polling")
    monkeypatch.setenv("RP1_ZMQ_ENDPOINT", "tcp://*:28701")
    for path in (
        PROJECT_ROOT / "configs/teleop_ros2.yaml",
        PROJECT_ROOT / "configs/teleop_zmq.yaml",
    ):
        peeked = inspect_yaml_body_retarget(path)
        assert peeked["processor"] == "rp1_gmr"
        assert peeked["kind"] == "gmr"
        assert peeked["robot_xml"]
        assert peeked["ik_config"]
        config = load_config(path)
        assert resolve_retargeter("rp1_gmr", config.processor_options["rp1_gmr"]) == "gmr"


def test_omitted_retargeter_defaults_to_gmr():
    config = TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": dict(GMR_ASSETS)})
    assert resolve_retargeter("rp1_gmr", config.processor_options["rp1_gmr"]) == "gmr"


def test_rp1_body_alias_defaults_to_gmr():
    config = TeleopConfig(processors=("rp1_body",), processor_options={"rp1_body": dict(GMR_ASSETS)})
    assert resolve_retargeter("rp1_body", config.processor_options["rp1_body"]) == "gmr"


def test_rp1_soma_alias_forces_soma():
    config = TeleopConfig(
        processors=("rp1_soma",),
        processor_options={"rp1_soma": {"soma": _soma_options()}},
    )
    assert resolve_retargeter("rp1_soma", config.processor_options["rp1_soma"]) == "soma"


def test_rp1_gmr_can_select_soma_backend():
    options = {"retargeter": "soma", "soma": _soma_options()}
    config = TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": options})
    assert resolve_retargeter("rp1_gmr", config.processor_options["rp1_gmr"]) == "soma"


def test_rp1_soma_rejects_gmr_retargeter():
    with pytest.raises(TeleopValidationError, match="rp1_soma requires retargeter: soma"):
        TeleopConfig(
            processors=("rp1_soma",),
            processor_options={"rp1_soma": {"retargeter": "gmr", "soma": _soma_options()}},
        )


def test_missing_soma_fields_are_rejected():
    with pytest.raises(TeleopValidationError, match="soma.calibration"):
        TeleopConfig(
            processors=("rp1_gmr",),
            processor_options={
                "rp1_gmr": {
                    "retargeter": "soma",
                    "soma": {"robot": "rp1", "python": "/tmp/python"},
                }
            },
        )


def test_dual_body_processors_are_rejected():
    with pytest.raises(TeleopValidationError, match="only one RP1 body processor"):
        TeleopConfig(processors=("rp1_gmr", "rp1_soma"))


def test_supervision_accepts_rp1_soma_alias():
    config = TeleopConfig(
        components=("body", "controllers"),
        processors=("rp1_soma",),
        command_gate="always",
        processor_options={"rp1_soma": {"soma": _soma_options()}},
        supervision={"enabled": True, "delayed_after_ms": 100, "stale_after_ms": 150},
    )
    assert config.supervision["enabled"] is True


def test_visualization_accepts_rp1_soma_alias():
    config = TeleopConfig(
        components=("body", "controllers"),
        processors=("rp1_soma",),
        processor_options={"rp1_soma": {"soma": _soma_options()}},
        visualization={"enabled": True, "robot_config": "/tmp/rp1.yaml"},
    )
    assert config.visualization["enabled"] is True


def test_unknown_retargeter_is_rejected():
    with pytest.raises(TeleopValidationError, match="gmr or soma"):
        TeleopConfig(
            processors=("rp1_gmr",),
            processor_options={"rp1_gmr": {"retargeter": "official_soma"}},
        )


def test_build_processors_selects_soma_backend_without_starting_worker():
    config = TeleopConfig(
        processors=("rp1_gmr",),
        processor_options={
            "rp1_gmr": {
                "retargeter": "soma",
                "soma": _soma_options(),
                "align_pelvis_xy_yaw": False,
            }
        },
    )
    processors = build_processors(config)
    assert len(processors) == 1
    processor = processors[0]
    assert isinstance(processor, RP1BodyProcessor)
    assert processor.name == "rp1_gmr"
    assert isinstance(processor._backend, SomaBodyRetargeter)


def test_gmr_retargeter_requires_robot_xml_and_ik_config():
    with pytest.raises(TeleopValidationError, match="robot_xml"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": {"ik_config": "/tmp/ik.json"}})
    with pytest.raises(TeleopValidationError, match="ik_config"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": {"robot_xml": "/tmp/rp1.xml"}})
    with pytest.raises(TeleopValidationError, match="official GMR"):
        TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": {}})


def test_build_processors_default_gmr_backend():
    config = TeleopConfig(processors=("rp1_gmr",), processor_options={"rp1_gmr": dict(GMR_ASSETS)})
    processors = build_processors(config)
    assert isinstance(processors[0]._backend, GMRBodyRetargeter)
    assert processors[0].name == "rp1_gmr"
