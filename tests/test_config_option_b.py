from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from types import MappingProxyType
from typing import Any

import pytest
import yaml

from roboparty_teleop import __main__ as cli_main
from roboparty_teleop.acquisition import COMPONENT_FIELDS
from roboparty_teleop.config import (
    TeleopConfig,
    config_to_effective_dict,
    expand_config_value,
    inspect_yaml_body_retarget,
    load_config,
    normalize_source,
)
from roboparty_teleop.config_schema import (
    SCHEMA_PATH,
    build_config_json_schema,
    describe_schema_path,
)
from roboparty_teleop.contract import TeleopValidationError
from roboparty_teleop.deploy.config import DEPLOY_IDLE_PRESETS


PROJECT_ROOT = Path(__file__).resolve().parents[1]

GMR_RETARGET = {
    "robot_xml": "/tmp/rp1.xml",
    "ik_config": "/tmp/xrobot_to_rp1.json",
    "joint_count": 28,
}


def _write_yaml(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def _assert_plain_serializable(value: Any, path: str = "$") -> None:
    assert not isinstance(value, (tuple, set, frozenset, MappingProxyType)), (
        f"non-plain type {type(value).__name__} at {path}"
    )
    if isinstance(value, dict):
        for key, child in value.items():
            assert isinstance(key, str), f"non-str dict key {key!r} at {path}"
            _assert_plain_serializable(child, f"{path}.{key}")
    elif isinstance(value, list):
        for idx, child in enumerate(value):
            _assert_plain_serializable(child, f"{path}[{idx}]")
    else:
        assert value is None or isinstance(value, (bool, int, float, str)), (
            f"unexpected leaf type {type(value).__name__} at {path}"
        )


# ---------------------------------------------------------------------------
# 1. Source canonicalization
# ---------------------------------------------------------------------------


def test_source_canonicalization_yaml_and_direct(tmp_path: Path) -> None:
    assert normalize_source("pico") == "pico"
    assert normalize_source("xrobot") == "pico"
    assert normalize_source("  XRobot ") == "pico"
    assert normalize_source("pnlink") == "pnlink"

    pico_cfg = load_config(
        _write_yaml(
            tmp_path / "pico.yaml",
            """
input:
  source: pico
channels: {}
runtime:
  supervision: false
""",
        )
    )
    assert pico_cfg.source == "pico"

    legacy_xrobot_cfg = load_config(
        _write_yaml(
            tmp_path / "xrobot.yaml",
            """
input:
  source: xrobot
channels: {}
runtime:
  supervision: false
""",
        )
    )
    assert legacy_xrobot_cfg.source == "pico"

    pnlink_cfg = load_config(
        _write_yaml(
            tmp_path / "pnlink.yaml",
            """
input:
  source: pnlink
channels: {}
runtime:
  supervision: false
""",
        )
    )
    assert pnlink_cfg.source == "pnlink"

    default_cfg = load_config(
        _write_yaml(
            tmp_path / "default_source.yaml",
            """
input:
  rate_hz: 60.0
channels: {}
runtime:
  supervision: false
""",
        )
    )
    assert default_cfg.source == "pico"
    assert TeleopConfig(source="xrobot", processors=()).source == "pico"


@pytest.mark.parametrize("bad_source", ["optitrack", "", 123])
def test_source_canonicalization_rejects_invalid(tmp_path: Path, bad_source: Any) -> None:
    with pytest.raises(TeleopValidationError, match="input.source must be one of"):
        normalize_source(bad_source)

    cfg_path = _write_yaml(
        tmp_path / "bad_source.yaml",
        yaml.safe_dump({"input": {"source": bad_source}, "channels": {}}),
    )
    with pytest.raises(TeleopValidationError, match="input.source must be one of"):
        load_config(cfg_path)


# ---------------------------------------------------------------------------
# 2. Environment variable expansion
# ---------------------------------------------------------------------------


def test_env_var_expansion_colon_dash_default() -> None:
    expr = "${TEST_OPT_B_VAR:-fallback}"
    assert expand_config_value(expr, environ={}) == "fallback"
    assert expand_config_value(expr, environ={"TEST_OPT_B_VAR": ""}) == "fallback"
    assert expand_config_value(expr, environ={"TEST_OPT_B_VAR": "custom"}) == "custom"


def test_env_var_expansion_dash_default_preserves_empty_string() -> None:
    expr = "${TEST_OPT_B_VAR-fallback}"
    assert expand_config_value(expr, environ={}) == "fallback"
    assert expand_config_value(expr, environ={"TEST_OPT_B_VAR": ""}) == ""
    assert expand_config_value(expr, environ={"TEST_OPT_B_VAR": "custom"}) == "custom"


def test_env_var_expansion_strict_errors_when_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("STRICT_MISSING_OPT_B_VAR", raising=False)
    with pytest.raises(TeleopValidationError, match="STRICT_MISSING_OPT_B_VAR"):
        expand_config_value("${STRICT_MISSING_OPT_B_VAR}", environ={})

    assert (
        expand_config_value(
            {"nested": ["${STRICT_MISSING_OPT_B_VAR}/file.xml"]},
            environ={"STRICT_MISSING_OPT_B_VAR": "/opt/assets"},
        )
        == {"nested": ["/opt/assets/file.xml"]}
    )

    cfg_path = _write_yaml(
        tmp_path / "strict_env.yaml",
        """
input:
  source: pico
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: "${STRICT_MISSING_OPT_B_VAR}"
      ik_config: "/tmp/ik.json"
""",
    )
    with pytest.raises(TeleopValidationError, match="STRICT_MISSING_OPT_B_VAR"):
        load_config(cfg_path)


# ---------------------------------------------------------------------------
# 3. input.pnlink and TeleopConfig.pnlink
# ---------------------------------------------------------------------------


def test_input_pnlink_lowers_to_pn_and_legacy_pn_works(tmp_path: Path) -> None:
    pnlink_cfg = load_config(
        _write_yaml(
            tmp_path / "pnlink.yaml",
            """
input:
  source: pnlink
  rate_hz: 100.0
  pnlink:
    provider: jsonl
    replay_path: /tmp/pn_recording.jsonl
    loop_replay: true
    local_port: 7001
channels: {}
runtime:
  supervision: false
""",
        )
    )
    assert pnlink_cfg.pn["provider"] == "jsonl"
    assert pnlink_cfg.pn["replay_path"] == "/tmp/pn_recording.jsonl"
    assert pnlink_cfg.pn["loop_replay"] is True
    assert pnlink_cfg.pn["local_port"] == 7001
    assert pnlink_cfg.pnlink == pnlink_cfg.pn

    legacy_pn_cfg = load_config(
        _write_yaml(
            tmp_path / "legacy_pn.yaml",
            """
input:
  source: pnlink
  pn:
    provider: sdk
    server_ip: 127.0.0.1
    server_port: 7002
channels: {}
runtime:
  supervision: false
""",
        )
    )
    assert legacy_pn_cfg.pn["provider"] == "sdk"
    assert legacy_pn_cfg.pn["server_ip"] == "127.0.0.1"
    assert legacy_pn_cfg.pnlink == legacy_pn_cfg.pn


def test_input_pn_and_pnlink_conflict_raises(tmp_path: Path) -> None:
    cfg_path = _write_yaml(
        tmp_path / "pn_conflict.yaml",
        """
input:
  source: pnlink
  pn:
    provider: sdk
  pnlink:
    provider: sdk
channels: {}
runtime:
  supervision: false
""",
    )
    with pytest.raises(TeleopValidationError, match="input.pnlink or legacy input.pn"):
        load_config(cfg_path)


# ---------------------------------------------------------------------------
# 4. input.capture forms & auto-derivation
# ---------------------------------------------------------------------------


def test_input_capture_form_a_preserves_insertion_order(tmp_path: Path) -> None:
    cfg = load_config(
        _write_yaml(
            tmp_path / "capture_form_a.yaml",
            """
input:
  source: pico
  capture:
    hands:
      pose: true
      active: true
    body:
      pose: true
      velocity: false
      acceleration: false
    head:
      pose: false
    controllers:
      pose: false
      trigger: true
      grip: true
      axis: false
      axis_click: false
      primary: true
      secondary: false
    motion_trackers:
      pose: false
      velocity: false
      acceleration: false
channels: {}
runtime:
  supervision: false
  command_gate: always
""",
        )
    )
    assert cfg.components == ("hands", "body", "controllers")
    plan = cfg.acquisition_plan.as_dict()
    assert plan["hands"] == {"pose": True, "active": True}
    assert plan["body"] == {"pose": True, "velocity": False, "acceleration": False}
    assert plan["head"] == {"pose": False}
    assert plan["controllers"]["trigger"] is True
    assert plan["controllers"]["grip"] is True
    assert plan["controllers"]["primary"] is True
    assert plan["controllers"]["secondary"] is False
    assert plan["motion_trackers"] == {
        "pose": False,
        "velocity": False,
        "acceleration": False,
    }


def test_input_capture_form_b_list_and_shorthand_bool_null(tmp_path: Path) -> None:
    cfg = load_config(
        _write_yaml(
            tmp_path / "capture_mixed.yaml",
            """
input:
  source: pico
  capture:
    body: [pose, velocity]
    hands: [pose, active]
    controllers: true
    head: false
    motion_trackers: null
channels: {}
runtime:
  supervision: false
  command_gate: always
""",
        )
    )
    assert cfg.components == ("body", "hands", "controllers")
    plan = cfg.acquisition_plan.as_dict()
    assert plan["body"] == {"pose": True, "velocity": True, "acceleration": False}
    assert plan["hands"] == {"pose": True, "active": True}
    # controllers: true uses conservative safe defaults (pose only)
    assert plan["controllers"] == {
        "pose": True,
        "trigger": False,
        "grip": False,
        "axis": False,
        "axis_click": False,
        "primary": False,
        "secondary": False,
    }
    assert plan["head"] == {"pose": False}
    assert plan["motion_trackers"] == {
        "pose": False,
        "velocity": False,
        "acceleration": False,
    }


def test_input_capture_omission_auto_derives_from_channels_and_runtime(
    tmp_path: Path,
) -> None:
    # Pico with body + controller left_hand + dexpilot right_hand + supervision
    pico_cfg = load_config(
        _write_yaml(
            tmp_path / "auto_pico.yaml",
            """
input:
  source: pico
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
    output:
      type: sim2real_zmq
      endpoint: tcp://127.0.0.1:28701
  left_hand:
    retargeter: controller
  right_hand:
    retargeter: dexpilot
""",
        )
    )
    assert set(pico_cfg.components) == {"body", "controllers", "hands"}
    plan = pico_cfg.acquisition_plan.as_dict()
    assert plan["body"]["pose"] is True
    assert plan["controllers"]["trigger"] is True
    assert plan["controllers"]["grip"] is True
    assert plan["controllers"]["primary"] is True
    assert plan["controllers"]["secondary"] is True
    assert plan["hands"]["pose"] is True
    assert plan["hands"]["active"] is True
    assert plan["head"]["pose"] is False

    # PN-Link with body + supervision (controller_stop defaults to false, no controllers required)
    pn_cfg = load_config(
        _write_yaml(
            tmp_path / "auto_pnlink.yaml",
            """
input:
  source: pnlink
channels:
  body:
    retargeter: none
    retarget:
      joint_count: 28
runtime:
  supervision: true
""",
        )
    )
    assert pn_cfg.components == ("body",)
    assert pn_cfg.acquisition_plan.as_dict()["body"]["pose"] is True
    assert not any(pn_cfg.acquisition_plan.as_dict()["controllers"].values())



def test_input_capture_conflicts_with_legacy_blocks_and_mismatched_components(
    tmp_path: Path,
) -> None:
    conflict_body = _write_yaml(
        tmp_path / "conflict_body.yaml",
        """
input:
  source: pico
  capture:
    body: [pose]
  body:
    pose: true
channels: {}
runtime:
  supervision: false
""",
    )
    with pytest.raises(TeleopValidationError, match="input.capture or legacy input component blocks"):
        load_config(conflict_body)

    conflict_input_fields = _write_yaml(
        tmp_path / "conflict_input_fields.yaml",
        """
input:
  source: pico
  capture:
    body: [pose]
input_fields:
  body:
    pose: true
channels: {}
runtime:
  supervision: false
""",
    )
    with pytest.raises(TeleopValidationError, match="input.capture or legacy input component blocks"):
        load_config(conflict_input_fields)

    conflict_components = _write_yaml(
        tmp_path / "conflict_components.yaml",
        """
input:
  source: pico
  components: [body, hands]
  capture:
    body: [pose]
channels: {}
runtime:
  supervision: false
""",
    )
    with pytest.raises(TeleopValidationError, match="input.components does not match"):
        load_config(conflict_components)


# ---------------------------------------------------------------------------
# 5. Unified runtime: block
# ---------------------------------------------------------------------------


def test_runtime_block_lowering_full_and_defaults(tmp_path: Path) -> None:
    cfg = load_config(
        _write_yaml(
            tmp_path / "runtime_full.yaml",
            """
input:
  source: pico
  rate_hz: 100.0
  capture:
    body: [pose]
    controllers: [primary, secondary]
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
runtime:
  supervision: true
  publish_mode: event_driven
  output_rate_hz: 50.0
  stale_after_ms: 180.0
  delayed_after_ms: 90.0
  stale_action: hold_last
  startup_timeout_ms: 7500.0
  controller_stop: false
  rate_window_s: 2.5
""",
        )
    )
    # stale_after_ms auto-syncs freshness_timeout_ms when omitted
    assert cfg.freshness_timeout_ms == pytest.approx(180.0)
    assert cfg.startup_timeout_ms == pytest.approx(7500.0)
    # Nothing is sent by this config, so there is nothing to supervise.
    assert cfg.supervision["enabled"] is False
    assert cfg.supervision["publish_mode"] == "event_driven"
    assert cfg.supervision["output_rate_hz"] == pytest.approx(50.0)
    assert cfg.supervision["stale_after_ms"] == pytest.approx(180.0)
    assert cfg.supervision["delayed_after_ms"] == pytest.approx(90.0)
    assert cfg.supervision["stale_action"] == "hold_last"
    assert cfg.supervision["controller_stop"] is False
    assert cfg.supervision["rate_window_s"] == pytest.approx(2.5)


def test_runtime_omission_rules_and_pnlink_controller_stop_default(
    tmp_path: Path,
) -> None:
    # Pico with default publish_mode: fixed_rate and controller_stop: true -> omitted in supervision dict
    pico_cfg = load_config(
        _write_yaml(
            tmp_path / "runtime_pico_defaults.yaml",
            """
input:
  source: pico
  capture:
    body: [pose]
    controllers: [primary, secondary]
channels:
  body:
    retargeter: none
runtime:
  supervision: true
  publish_mode: fixed_rate
  controller_stop: true
""",
        )
    )
    assert "publish_mode" not in pico_cfg.supervision
    assert "controller_stop" not in pico_cfg.supervision

    # PN-Link defaults controller_stop to False
    pn_cfg = load_config(
        _write_yaml(
            tmp_path / "runtime_pnlink_defaults.yaml",
            """
input:
  source: pnlink
  capture:
    body: [pose]
channels:
  body:
    retargeter: none
runtime:
  supervision: true
""",
        )
    )
    assert pn_cfg.supervision["controller_stop"] is False
    assert "publish_mode" not in pn_cfg.supervision


_BODY_TO_ROBOT = """
input:
  source: pico
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
    output:
      type: ros2_float_array
      topic: /tracking/current_reference
      qos: reliable_history_21
"""


def test_outputs_are_always_supervised(tmp_path: Path) -> None:
    cfg = load_config(_write_yaml(tmp_path / "plain.yaml", _BODY_TO_ROBOT))
    assert cfg.supervision["enabled"] is True
    assert cfg.supervision["stale_after_ms"] == pytest.approx(200.0)


def test_retired_settings_still_load_and_are_reported_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deploy = "deploy:\n  enabled: true\n  idle_preset: rp1_28dof_stand\n"
    current = load_config(_write_yaml(tmp_path / "new.yaml", _BODY_TO_ROBOT + deploy))
    assert capsys.readouterr().err == ""

    old = load_config(
        _write_yaml(
            tmp_path / "old.yaml",
            _BODY_TO_ROBOT
            + "runtime:\n  supervision: true\n  command_gate: always\n"
            + "  stale_after_ms: 180\n  delayed_after_ms: 90\n"
            + deploy
            + "  source_timeout_ms: 1000\n",
        )
    )
    assert old.deploy == current.deploy
    assert old.supervision["stale_after_ms"] == pytest.approx(180.0)
    note = capsys.readouterr().err
    assert note.count("\n") == 1
    for text in ("runtime.command_gate", "runtime.supervision", "source_timeout_ms: 1000", "after 180 ms"):
        assert text in note


def test_retired_legacy_blocks_keep_their_other_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The format used by the WBC robot repository's operator config."""

    cfg = load_config(
        _write_yaml(
            tmp_path / "legacy.yaml",
            """
input:
  source: xrobot
  components: [body, controllers]
processing:
  retarget: true
  processors: [rp1_gmr]
  options:
    rp1_gmr:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
outputs:
- type: ros2_float_array
  processor: rp1_gmr
  topic: /tracking/current_reference
  qos: reliable_history_21
safety:
  startup_timeout_ms: 60000
  freshness_timeout_ms: 300
  command_gate: always
supervision:
  enabled: true
  output_rate_hz: 40
  delayed_after_ms: 120
  stale_after_ms: 260
deploy:
  enabled: true
  idle_preset: rp1_28dof_stand
  source_timeout_ms: 1000
""",
        )
    )
    assert cfg.startup_timeout_ms == 60000
    assert cfg.supervision["enabled"] is True
    assert cfg.supervision["output_rate_hz"] == 40
    assert cfg.supervision["delayed_after_ms"] == 120
    assert cfg.supervision["stale_after_ms"] == 260
    assert "after 260 ms" in capsys.readouterr().err


def test_notice_reports_the_effective_loss_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    load_config(
        _write_yaml(
            tmp_path / "long.yaml",
            _BODY_TO_ROBOT
            + "runtime:\n  freshness_timeout_ms: 1000\n"
            + "deploy:\n  enabled: true\n  idle_preset: rp1_28dof_stand\n"
            + "  source_timeout_ms: 500\n",
        )
    )
    assert "after 1000 ms without data" in capsys.readouterr().err


def test_top_level_supervision_cannot_be_a_switch(tmp_path: Path) -> None:
    for value in ("false", "true"):
        with pytest.raises(TeleopValidationError, match="must be a mapping"):
            load_config(_write_yaml(tmp_path / "top.yaml", _BODY_TO_ROBOT + f"supervision: {value}\n"))


def test_old_preview_file_with_unused_limits_still_loads(tmp_path: Path) -> None:
    text = (
        "input:\n  source: pico\nchannels: {}\nruntime:\n  supervision: false\n"
        "  freshness_timeout_ms: 200\n  stale_after_ms: 500\n"
    )
    cfg = load_config(_write_yaml(tmp_path / "preview.yaml", text))
    assert cfg.supervision["stale_after_ms"] == pytest.approx(200.0)


@pytest.mark.parametrize("setting", ["supervision: false", "command_gate: controller"])
def test_settings_that_bypass_the_supervisor_are_rejected_with_outputs(
    tmp_path: Path, setting: str
) -> None:
    runtime = f"runtime:\n  {setting}\n"
    with pytest.raises(TeleopValidationError, match="cannot be used with outputs"):
        load_config(_write_yaml(tmp_path / "bad.yaml", _BODY_TO_ROBOT + runtime))
    # Without outputs there is nothing to protect, so old preview files load.
    preview = "input:\n  source: pico\nchannels: {}\n" + runtime
    assert load_config(_write_yaml(tmp_path / "ok.yaml", preview)).outputs == ()


def test_unknown_command_gate_is_still_an_error(tmp_path: Path) -> None:
    text = "input:\n  source: pico\nchannels: {}\nruntime:\n  command_gate: maybe\n"
    with pytest.raises(TeleopValidationError, match="controller or always"):
        load_config(_write_yaml(tmp_path / "gate.yaml", text))


def test_runtime_conflicts_with_legacy_safety_or_supervision(tmp_path: Path) -> None:
    conflict_safety = _write_yaml(
        tmp_path / "conflict_safety.yaml",
        """
input:
  source: pico
channels: {}
runtime:
  supervision: false
safety:
  command_gate: always
""",
    )
    with pytest.raises(TeleopValidationError, match="runtime or legacy safety/supervision"):
        load_config(conflict_safety)

    conflict_supervision = _write_yaml(
        tmp_path / "conflict_supervision.yaml",
        """
input:
  source: pico
channels: {}
runtime:
  supervision: false
supervision:
  enabled: false
""",
    )
    with pytest.raises(TeleopValidationError, match="runtime or legacy safety/supervision"):
        load_config(conflict_supervision)


# ---------------------------------------------------------------------------
# 6. Option B channels: lowering
# ---------------------------------------------------------------------------


def test_channels_body_retargeters_lowering(tmp_path: Path) -> None:
    # gmr
    gmr_cfg = load_config(
        _write_yaml(
            tmp_path / "ch_gmr.yaml",
            """
input:
  source: pico
channels:
  body:
    retargeter: gmr
    robot: rp1_28dof
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
    output:
      type: sim2real_zmq
      endpoint: tcp://127.0.0.1:28701
""",
        )
    )
    assert gmr_cfg.processors == ("rp1_gmr",)
    assert gmr_cfg.processor_options["rp1_gmr"]["retargeter"] == "gmr"
    assert gmr_cfg.processor_options["rp1_gmr"]["target_robot"] == "rp1_28dof"
    assert gmr_cfg.outputs[0]["processor"] == "rp1_gmr"
    assert gmr_cfg.outputs[0]["type"] == "sim2real_zmq"

    # pn_mink with execution mapping
    pn_mink_cfg = load_config(
        _write_yaml(
            tmp_path / "ch_pn_mink.yaml",
            """
input:
  source: pnlink
channels:
  body:
    retargeter: pn_mink
    execution:
      mode: external_python
      python: /tmp/mink_py
      timeout_ms: 80.0
      startup_timeout_ms: 9000.0
    retarget:
      calibration: /tmp/cal.json
      dt: 0.01
      joint_count: 28
""",
        )
    )
    assert pn_mink_cfg.processors == ("rp1_body",)
    pn_opts = pn_mink_cfg.processor_options["rp1_body"]["pn_mink"]
    assert pn_opts["execution"] == "external_python"
    assert pn_opts["python"] == "/tmp/mink_py"
    assert pn_opts["calibration"] == "/tmp/cal.json"
    assert pn_opts["dt"] == pytest.approx(0.01)
    assert pn_opts["timeout_ms"] == pytest.approx(80.0)
    assert pn_opts["startup_timeout_ms"] == pytest.approx(9000.0)
    assert pn_mink_cfg.channels["body"]["execution"] == "external_python"
    assert pn_mink_cfg.channels["body"]["timeout_ms"] == pytest.approx(80.0)

    # frax with execution mapping (python packed into frax sub-dict)
    frax_cfg = load_config(
        _write_yaml(
            tmp_path / "ch_frax.yaml",
            """
input:
  source: pico
channels:
  body:
    retargeter: frax
    execution:
      mode: external_python
      python: /tmp/frax_py
    retarget:
      ik_config: /tmp/ik.json
      urdf: /tmp/rp1.urdf
      spheres: /tmp/spheres.yml
      joint_count: 28
""",
        )
    )
    assert frax_cfg.processors == ("rp1_gmr",)
    frax_opts = frax_cfg.processor_options["rp1_gmr"]["frax"]
    assert frax_opts["python"] == "/tmp/frax_py"
    assert frax_opts["urdf"] == "/tmp/rp1.urdf"
    assert frax_opts["spheres"] == "/tmp/spheres.yml"

    # soma with execution mapping (python packed into soma sub-dict)
    soma_cfg = load_config(
        _write_yaml(
            tmp_path / "ch_soma.yaml",
            """
input:
  source: pico
channels:
  body:
    retargeter: soma
    execution:
      mode: external_python
      python: /tmp/hhtools_py
    retarget:
      robot: rp1_28dof
      calibration: /tmp/soma_cal.yaml
      joint_count: 28
""",
        )
    )
    assert soma_cfg.processors == ("rp1_gmr",)
    soma_opts = soma_cfg.processor_options["rp1_gmr"]["soma"]
    assert soma_opts["robot"] == "rp1_28dof"
    assert soma_opts["calibration"] == "/tmp/soma_cal.yaml"
    assert soma_opts["python"] == "/tmp/hhtools_py"

    # none
    none_cfg = load_config(
        _write_yaml(
            tmp_path / "ch_none.yaml",
            """
input:
  source: pico
channels:
  body:
    retargeter: none
    retarget:
      joint_count: 28
""",
        )
    )
    assert none_cfg.processors == ("rp1_body",)
    assert none_cfg.processor_options["rp1_body"]["retargeter"] == "none"


def test_channels_hands_disabled_and_execution_forms(tmp_path: Path) -> None:
    cfg = load_config(
        _write_yaml(
            tmp_path / "ch_multi.yaml",
            """
input:
  source: pico
channels:
  body:
    retargeter: none
    retarget:
      joint_count: 28
  left_hand:
    retargeter: controller
    execution: inproc
    output:
      type: ros2_dexhand
      topic: /dexhand_left/cmd
  right_hand:
    retargeter: dexpilot
    execution:
      mode: spawn
      timeout_ms: 45.0
      startup_timeout_ms: 4000.0
    outputs:
      - type: ros2_dexhand
        topic: /dexhand_right/cmd
      - type: ros2_dexhand
        topic: /dexhand_right/cmd_mirror
""",
        )
    )
    assert cfg.processors == ("rp1_body", "rp_hand_left", "rp_hand_right")
    assert cfg.processor_options["rp_hand_left"]["retargeter"] == "controller"
    assert cfg.processor_options["rp_hand_left"]["execution"] == "inproc"
    assert cfg.processor_options["rp_hand_right"]["retargeter"] == "dexpilot"
    assert cfg.processor_options["rp_hand_right"]["execution"] == "spawn"
    assert cfg.processor_options["rp_hand_right"]["timeout_ms"] == pytest.approx(45.0)
    assert cfg.processor_options["rp_hand_right"]["startup_timeout_ms"] == pytest.approx(4000.0)
    assert cfg.channels["right_hand"]["timeout_ms"] == pytest.approx(45.0)

    # Outputs: 1 from left_hand + 2 from right_hand
    assert len(cfg.outputs) == 3
    assert [o["processor"] for o in cfg.outputs] == [
        "rp_hand_left",
        "rp_hand_right",
        "rp_hand_right",
    ]
    assert [o["topic"] for o in cfg.outputs] == [
        "/dexhand_left/cmd",
        "/dexhand_right/cmd",
        "/dexhand_right/cmd_mirror",
    ]

    # Disabled channels are recorded in cfg.channels without adding processors or outputs
    disabled_cfg = load_config(
        _write_yaml(
            tmp_path / "ch_disabled.yaml",
            """
input:
  source: pico
channels:
  body:
    enabled: false
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
    output:
      type: sim2real_zmq
      endpoint: tcp://127.0.0.1:28701
  left_hand:
    enabled: false
    retargeter: controller
    output:
      type: ros2_dexhand
      topic: /dexhand_left/cmd
  right_hand:
    retargeter: controller
""",
        )
    )
    assert disabled_cfg.channels["body"]["enabled"] is False
    assert disabled_cfg.channels["left_hand"]["enabled"] is False
    assert disabled_cfg.processors == ("rp_hand_right",)
    assert disabled_cfg.outputs == ()

    # Hand retargeter: none also works
    none_hand_cfg = load_config(
        _write_yaml(
            tmp_path / "ch_hand_none.yaml",
            """
input:
  source: pico
channels:
  left_hand:
    retargeter: none
    execution: spawn
""",
        )
    )
    assert none_hand_cfg.processors == ("rp_hand_left",)
    assert none_hand_cfg.processor_options["rp_hand_left"]["retargeter"] == "none"
    assert none_hand_cfg.processor_options["rp_hand_left"]["execution"] == "spawn"


def test_channels_conflicts_output_vs_outputs_and_legacy_processing(
    tmp_path: Path,
) -> None:
    both_out = _write_yaml(
        tmp_path / "both_out.yaml",
        """
input:
  source: pico
channels:
  left_hand:
    retargeter: controller
    output:
      type: ros2_dexhand
      topic: /dexhand_left/cmd
    outputs:
      - type: ros2_dexhand
        topic: /dexhand_left/cmd2
runtime:
  supervision: false
""",
    )
    with pytest.raises(TeleopValidationError, match="cannot specify both 'output' and 'outputs'"):
        load_config(both_out)

    conflict_processing = _write_yaml(
        tmp_path / "conflict_processing.yaml",
        """
input:
  source: pico
channels:
  body:
    retargeter: none
    retarget:
      joint_count: 28
processing:
  processors: [rp1_body]
""",
    )
    with pytest.raises(TeleopValidationError, match="Option B channels.*legacy processing/outputs"):
        load_config(conflict_processing)

    conflict_outputs = _write_yaml(
        tmp_path / "conflict_outputs.yaml",
        """
input:
  source: pico
channels:
  left_hand:
    retargeter: controller
    output:
      type: ros2_dexhand
      topic: /dexhand_left/cmd
outputs:
  - type: ros2_dexhand
    processor: rp_hand_left
    topic: /dexhand_left/cmd
""",
    )
    with pytest.raises(TeleopValidationError, match="Option B channels.*legacy processing/outputs"):
        load_config(conflict_outputs)


# ---------------------------------------------------------------------------
# 7. deploy.idle_preset
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("preset_name", ["rp1_28dof_default", "rp1_28dof_stand"])
def test_deploy_idle_preset_resolves_and_allows_field_override(
    tmp_path: Path, preset_name: str
) -> None:
    cfg = load_config(
        _write_yaml(
            tmp_path / f"deploy_{preset_name}.yaml",
            f"""
input:
  source: pico
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
    output:
      type: ros2_float_array
      topic: /tracking/reference
      qos: reliable_history_21
runtime:
  supervision: true
deploy:
  enabled: true
  idle_preset: {preset_name}
""",
        )
    )
    expected = DEPLOY_IDLE_PRESETS[preset_name]
    assert cfg.deploy["enabled"] is True
    assert cfg.deploy["idle_root_position"] == expected["idle_root_position"]
    assert cfg.deploy["idle_root_orientation"] == expected["idle_root_orientation"]
    assert cfg.deploy["idle_joint_position"] == expected["idle_joint_position"]

    override_cfg = load_config(
        _write_yaml(
            tmp_path / f"deploy_override_{preset_name}.yaml",
            f"""
input:
  source: pico
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
    output:
      type: ros2_float_array
      topic: /tracking/reference
      qos: reliable_history_21
runtime:
  supervision: true
deploy:
  enabled: true
  idle_preset: {preset_name}
  idle_root_position: [0.1, -0.2, 0.85]
""",
        )
    )
    assert override_cfg.deploy["idle_root_position"] == (0.1, -0.2, 0.85)
    assert override_cfg.deploy["idle_root_orientation"] == expected["idle_root_orientation"]
    assert override_cfg.deploy["idle_joint_position"] == expected["idle_joint_position"]


def test_deploy_unknown_idle_preset_rejected_even_when_disabled(tmp_path: Path) -> None:
    cfg_path = _write_yaml(
        tmp_path / "deploy_bad_preset.yaml",
        """
input:
  source: pico
channels: {}
runtime:
  supervision: false
deploy:
  enabled: false
  idle_preset: nonexistent_preset
""",
    )
    with pytest.raises(TeleopValidationError, match="unsupported deploy.idle_preset"):
        load_config(cfg_path)


# ---------------------------------------------------------------------------
# 8. inspect_yaml_body_retarget() on Option B YAML
# ---------------------------------------------------------------------------


def test_inspect_yaml_body_retarget_option_b_preserves_unexpanded_env_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in (
        "UNSET_ROBOT_XML",
        "UNSET_IK_CONFIG",
        "UNSET_SOMA_CAL",
        "UNSET_SOMA_PY",
        "UNSET_FRAX_PY",
        "UNSET_FRAX_URDF",
        "UNSET_PN_CAL",
        "UNSET_PN_PY",
    ):
        monkeypatch.delenv(var, raising=False)

    gmr_info = inspect_yaml_body_retarget(
        _write_yaml(
            tmp_path / "inspect_gmr.yaml",
            """
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: "${UNSET_ROBOT_XML}"
      ik_config: "${UNSET_IK_CONFIG}"
""",
        )
    )
    assert gmr_info["processor"] == "rp1_gmr"
    assert gmr_info["kind"] == "gmr"
    assert gmr_info["robot_xml"] == "${UNSET_ROBOT_XML}"
    assert gmr_info["ik_config"] == "${UNSET_IK_CONFIG}"

    soma_info = inspect_yaml_body_retarget(
        _write_yaml(
            tmp_path / "inspect_soma.yaml",
            """
channels:
  body:
    retargeter: soma
    execution:
      mode: external_python
      python: "${UNSET_SOMA_PY}"
    retarget:
      robot: rp1_28dof
      calibration: "${UNSET_SOMA_CAL}"
""",
        )
    )
    assert soma_info["processor"] == "rp1_gmr"
    assert soma_info["kind"] == "soma"
    assert soma_info["soma"]["calibration"] == "${UNSET_SOMA_CAL}"
    assert soma_info["soma"]["python"] == "${UNSET_SOMA_PY}"

    frax_info = inspect_yaml_body_retarget(
        _write_yaml(
            tmp_path / "inspect_frax.yaml",
            """
channels:
  body:
    retargeter: frax
    execution:
      mode: external_python
      python: "${UNSET_FRAX_PY}"
    retarget:
      ik_config: "${UNSET_IK_CONFIG}"
      urdf: "${UNSET_FRAX_URDF}"
""",
        )
    )
    assert frax_info["processor"] == "rp1_gmr"
    assert frax_info["kind"] == "frax"
    assert frax_info["frax"]["python"] == "${UNSET_FRAX_PY}"
    assert frax_info["frax"]["urdf"] == "${UNSET_FRAX_URDF}"
    assert frax_info["ik_config"] == "${UNSET_IK_CONFIG}"

    pn_mink_info = inspect_yaml_body_retarget(
        _write_yaml(
            tmp_path / "inspect_pn_mink.yaml",
            """
channels:
  body:
    retargeter: pn_mink
    execution:
      mode: external_python
      python: "${UNSET_PN_PY}"
    retarget:
      calibration: "${UNSET_PN_CAL}"
""",
        )
    )
    assert pn_mink_info["processor"] == "rp1_body"
    assert pn_mink_info["kind"] == "pn_mink"
    assert pn_mink_info["pn_mink"]["calibration"] == "${UNSET_PN_CAL}"
    assert pn_mink_info["pn_mink"]["python"] == "${UNSET_PN_PY}"

    none_info = inspect_yaml_body_retarget(
        _write_yaml(
            tmp_path / "inspect_none.yaml",
            """
channels:
  body:
    retargeter: none
""",
        )
    )
    assert none_info["processor"] == "rp1_body"
    assert none_info["kind"] == "none"

    disabled_info = inspect_yaml_body_retarget(
        _write_yaml(
            tmp_path / "inspect_disabled.yaml",
            """
channels:
  body:
    enabled: false
    retargeter: gmr
""",
        )
    )
    assert disabled_info["processor"] is None
    assert disabled_info["kind"] is None


# ---------------------------------------------------------------------------
# 9. config_to_effective_dict() round-trip
# ---------------------------------------------------------------------------


def test_config_to_effective_dict_plain_types_and_round_trip(tmp_path: Path) -> None:
    original = load_config(
        _write_yaml(
            tmp_path / "orig_pico.yaml",
            """
input:
  source: pico
  mode: polling
  rate_hz: 60.0
  capture:
    body: [pose]
    controllers: [pose, trigger, grip, primary, secondary]
    hands: [pose, active]
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
    output:
      type: ros2_float_array
      topic: /tracking/reference
      qos: reliable_history_21
  left_hand:
    retargeter: controller
    execution: inproc
    output:
      type: ros2_dexhand
      topic: /dexhand_left/cmd
  right_hand:
    retargeter: dexpilot
    execution:
      mode: spawn
      timeout_ms: 50.0
    output:
      type: ros2_dexhand
      topic: /dexhand_right/cmd
runtime:
  supervision: true
  publish_mode: event_driven
  output_rate_hz: 60.0
  stale_after_ms: 200.0
  delayed_after_ms: 100.0
  stale_action: stop
  startup_timeout_ms: 5000.0
  controller_stop: true
""",
        )
    )
    effective = config_to_effective_dict(original)
    _assert_plain_serializable(effective)
    # JSON and YAML serialization both succeed without custom representers
    json.dumps(effective)
    dumped_yaml = yaml.safe_dump(effective, sort_keys=False, allow_unicode=True)

    reloaded = load_config(_write_yaml(tmp_path / "reloaded_pico.yaml", dumped_yaml))
    assert reloaded.source == original.source
    assert reloaded.source_mode == original.source_mode
    assert reloaded.rate_hz == pytest.approx(original.rate_hz)
    assert reloaded.freshness_timeout_ms == pytest.approx(original.freshness_timeout_ms)
    assert reloaded.startup_timeout_ms == pytest.approx(original.startup_timeout_ms)
    assert reloaded.components == original.components
    assert reloaded.acquisition_plan.as_dict() == original.acquisition_plan.as_dict()
    assert reloaded.processors == original.processors
    assert reloaded.retarget == original.retarget
    assert reloaded.processor_options == original.processor_options
    assert reloaded.outputs == original.outputs
    assert reloaded.supervision == original.supervision
    assert reloaded.visualization == original.visualization
    assert reloaded.pico_topics == original.pico_topics
    assert reloaded.deploy == original.deploy
    assert reloaded.pn == original.pn


def test_config_to_effective_dict_round_trip_pnlink(tmp_path: Path) -> None:
    original = load_config(
        _write_yaml(
            tmp_path / "orig_pnlink.yaml",
            """
input:
  source: pnlink
  rate_hz: 100.0
  pnlink:
    provider: jsonl
    replay_path: /tmp/sample.jsonl
    loop_replay: false
channels:
  body:
    retargeter: pn_mink
    execution:
      mode: spawn
      timeout_ms: 60.0
    retarget:
      calibration: /tmp/pn_cal.json
      joint_count: 28
runtime:
  supervision: true
  publish_mode: event_driven
  stale_after_ms: 250.0
""",
        )
    )
    effective = config_to_effective_dict(original)
    _assert_plain_serializable(effective)
    dumped = yaml.safe_dump(effective, sort_keys=False, allow_unicode=True)
    reloaded = load_config(_write_yaml(tmp_path / "reloaded_pnlink.yaml", dumped))
    assert reloaded.source == "pnlink"
    assert reloaded.pnlink == original.pnlink
    assert reloaded.processors == original.processors
    assert reloaded.processor_options == original.processor_options
    assert reloaded.supervision == original.supervision
    assert reloaded.acquisition_plan.as_dict() == original.acquisition_plan.as_dict()


def test_config_to_effective_dict_round_trip_deploy_enabled(tmp_path: Path) -> None:
    original = load_config(
        _write_yaml(
            tmp_path / "orig_deploy.yaml",
            """
input:
  source: pico
  rate_hz: 50.0
  capture:
    body: [pose]
    controllers: [primary]
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
    output:
      type: ros2_float_array
      topic: /tracking/current_reference
      qos: reliable_history_21
runtime:
  supervision: true
  output_rate_hz: 50.0
  stale_after_ms: 200.0
  delayed_after_ms: 100.0
deploy:
  enabled: true
  idle_preset: rp1_28dof_stand
  publish_joint_offsets:
    left_hip_pitch_joint: -0.1
    right_hip_pitch_joint: 0.1
  transition_steps: 50
""",
        )
    )
    effective = config_to_effective_dict(original)
    _assert_plain_serializable(effective)
    assert effective["deploy"]["publish_joint_offsets"] == {
        "left_hip_pitch_joint": -0.1,
        "right_hip_pitch_joint": 0.1,
    }
    dumped = yaml.safe_dump(effective, sort_keys=False, allow_unicode=True)
    reloaded = load_config(_write_yaml(tmp_path / "reloaded_deploy.yaml", dumped))
    assert reloaded.deploy == original.deploy


# ---------------------------------------------------------------------------
# 10. JSON Schema drift check & describe_schema_path()
# ---------------------------------------------------------------------------


def test_json_schema_file_matches_generated_schema() -> None:
    assert SCHEMA_PATH.is_file(), f"missing generated schema at {SCHEMA_PATH}"
    on_disk = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    generated = build_config_json_schema()
    assert on_disk == generated


def test_describe_schema_path_valid_and_unknown() -> None:
    root_desc = describe_schema_path(None)
    assert "Path: (root)" in root_desc
    for section in ("input", "channels", "runtime", "deploy"):
        assert section in root_desc

    capture_desc = describe_schema_path("input.capture")
    assert "Path: input.capture" in capture_desc
    for comp in COMPONENT_FIELDS:
        assert comp in capture_desc

    runtime_desc = describe_schema_path("runtime")
    assert "Path: runtime" in runtime_desc
    assert "supervision" in runtime_desc
    assert "stale_after_ms" in runtime_desc

    body_desc = describe_schema_path("channels.body")
    assert "Path: channels.body" in body_desc
    assert "retargeter" in body_desc
    assert "execution" in body_desc

    preset_desc = describe_schema_path("deploy.idle_preset")
    assert "Path: deploy.idle_preset" in preset_desc
    assert "rp1_28dof_default" in preset_desc
    assert "rp1_28dof_stand" in preset_desc

    with pytest.raises(ValueError, match="Unknown config key"):
        describe_schema_path("input.no_such_option")
    with pytest.raises(ValueError, match="leaf node"):
        describe_schema_path("deploy.idle_preset.extra")


# ---------------------------------------------------------------------------
# 11. CLI --show-effective and --describe in roboparty_teleop/__main__.py
# ---------------------------------------------------------------------------


def test_cli_describe_and_show_effective(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # capsys replaces sys.stderr with a StringIO lacking fileno(), so stub faulthandler
    monkeypatch.setattr(cli_main.faulthandler, "enable", lambda *args, **kwargs: None)
    monkeypatch.setattr(cli_main.faulthandler, "register", lambda *args, **kwargs: None)

    # --describe input.capture
    monkeypatch.setattr(sys, "argv", ["roboparty_teleop", "--describe", "input.capture"])
    rc = cli_main.main()
    captured = capsys.readouterr()
    assert rc == 0
    assert "Path: input.capture" in captured.out
    assert "body" in captured.out
    assert "controllers" in captured.out

    # --describe deploy.idle_preset
    monkeypatch.setattr(
        sys, "argv", ["roboparty_teleop", "--describe", "deploy.idle_preset"]
    )
    rc = cli_main.main()
    captured = capsys.readouterr()
    assert rc == 0
    assert "Path: deploy.idle_preset" in captured.out
    assert "rp1_28dof_default" in captured.out

    # --describe (root)
    monkeypatch.setattr(sys, "argv", ["roboparty_teleop", "--describe"])
    rc = cli_main.main()
    captured = capsys.readouterr()
    assert rc == 0
    assert "Path: (root)" in captured.out

    # --describe unknown path returns exit code 2
    monkeypatch.setattr(
        sys, "argv", ["roboparty_teleop", "--describe", "unknown.section"]
    )
    rc = cli_main.main()
    captured = capsys.readouterr()
    assert rc == 2
    assert "Unknown config key" in captured.err

    # --show-effective --config <tmp_yaml>
    tmp_yaml = _write_yaml(
        tmp_path / "cli_effective.yaml",
        """
input:
  source: pico
  rate_hz: 50.0
channels:
  body:
    retargeter: gmr
    retarget:
      robot_xml: /tmp/rp1.xml
      ik_config: /tmp/ik.json
      joint_count: 28
runtime:
  supervision: false
""",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["roboparty_teleop", "--show-effective", "--config", str(tmp_yaml)],
    )
    rc = cli_main.main()
    captured = capsys.readouterr()
    assert rc == 0
    parsed = yaml.safe_load(captured.out)
    assert isinstance(parsed, dict)
    expected = config_to_effective_dict(load_config(tmp_yaml))
    assert parsed == expected


# ---------------------------------------------------------------------------
# 12. Every shipped YAML config loads cleanly
# ---------------------------------------------------------------------------


_DUMMY_ENV_DEFAULTS: dict[str, str] = {
    "TELEOP_ASSETS": str(PROJECT_ROOT / "assets"),
    "RP1_ROBOT_XML": "/tmp/rp1_24dof.xml",
    "RP1_GMR_IK_CONFIG": "/tmp/xrobot_to_rp1_24dof.json",
    "RP1_VISUALIZATION_CONFIG": str(PROJECT_ROOT / "configs" / "robots" / "rp1_24dof.yaml"),
    "RP1_28DOF_ROBOT_XML": "/tmp/rp1_28dof.xml",
    "RP1_28DOF_GMR_IK_CONFIG": "/tmp/xrobot_to_rp1_28dof.json",
    "RP1_28DOF_VISUALIZATION_CONFIG": str(PROJECT_ROOT / "configs" / "robots" / "rp1_28dof.yaml"),
    "RP1_28DOF_URDF": "/tmp/rp1_28dof.urdf",
    "RP1_28DOF_FRAX_SPHERES": "/tmp/rp1_28dof_spheres.yml",
    "FRAX_PYTHON": "/tmp/frax_python",
    "SOMA_PYTHON": "/tmp/soma_python",
    "HHTOOLS_PYTHON": "/tmp/hhtools_python",
    "RP1_SOMA_CALIBRATION": "/tmp/rp1_soma_calibration.yaml",
    "PN_SDK_DIR": "/tmp/pn_sdk",
    "PN_RP1_SDK_DIR": "/tmp/pn_sdk",
    "PN_CALIBRATION": "/tmp/pn_calibration.json",
    "RP1_HUMAN_HEIGHT": "1.75",
    "RP1_ZMQ_ENDPOINT": "tcp://127.0.0.1:28701",
    "UFO_BACKWARD_ONNX": "/tmp/ufo_backward.onnx",
    "XR_SOURCE_MODE": "polling",
    "RPHAND_CONFIG": str(PROJECT_ROOT / "configs" / "hands" / "rphand.yaml"),
    "RPHAND_CONTROLLER_CONFIG": str(PROJECT_ROOT / "configs" / "hands" / "controller.yaml"),
    "RPHAND_DEXPILOT_CONFIG": str(PROJECT_ROOT / "configs" / "hands" / "rp_hand_dexpilot.yaml"),
    "PN_HAND_DEXPILOT_CONFIG": str(PROJECT_ROOT / "configs" / "hands" / "pn_hand_dexpilot.yaml"),
}


def _collect_shipped_teleop_yamls() -> list[Path]:
    paths: list[Path] = [PROJECT_ROOT / "roboparty_teleop" / "default.yaml"]
    paths.extend(sorted((PROJECT_ROOT / "configs").glob("teleop_*.yaml")))
    paths.extend(sorted((PROJECT_ROOT / "configs" / "rp1_deploy").glob("*.yaml")))
    reference = PROJECT_ROOT / "configs" / "reference.full.yaml"
    if reference.is_file():
        paths.append(reference)
    return paths


def test_every_shipped_yaml_config_loads_and_renders_effective_yaml(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key, fallback in _DUMMY_ENV_DEFAULTS.items():
        if not os.environ.get(key):
            monkeypatch.setenv(key, fallback)

    shipped = _collect_shipped_teleop_yamls()
    assert len(shipped) >= 15

    for path in shipped:
        cfg = load_config(path)
        assert isinstance(cfg, TeleopConfig), path
        effective = config_to_effective_dict(cfg)
        _assert_plain_serializable(effective, path=str(path))
        dumped = yaml.safe_dump(effective, sort_keys=False, allow_unicode=True)
        parsed = yaml.safe_load(dumped)
        assert isinstance(parsed, dict), path
        assert {"input", "channels", "runtime"} <= set(parsed), path
