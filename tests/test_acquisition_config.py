from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from roboparty_teleop.acquisition import AcquisitionPlan, COMPONENT_FIELDS
from roboparty_teleop.config import TeleopConfig, load_config
from roboparty_teleop.contract import TeleopValidationError


GMR_OPTIONS = {
    "robot_xml": "/tmp/rp1.xml",
    "ik_config": "/tmp/xrobot_to_rp1.json",
    "joint_count": 24,
}


def _write_config(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _supervised_config(**overrides) -> TeleopConfig:
    values = {
        "components": ("body", "controllers"),
        "input_fields": {
            "body": {"pose": True},
            "controllers": {
                "pose": True,
                "primary": True,
                "secondary": False,
            },
        },
        "processors": ("rp1_gmr",),
        "processor_options": {"rp1_gmr": dict(GMR_OPTIONS)},
        "command_gate": "always",
        "freshness_timeout_ms": 200.0,
        "supervision": {
            "enabled": True,
            "delayed_after_ms": 100.0,
            "stale_after_ms": 150.0,
        },
    }
    values.update(overrides)
    return TeleopConfig(**values)


def _deploy_options() -> dict:
    return {
        "enabled": True,
        "idle_root_position": [0.0, 0.0, 0.75],
        "idle_root_orientation": [1.0, 0.0, 0.0, 0.0],
        "idle_joint_position": [0.0] * 24,
    }


def test_component_field_schema_covers_every_supported_input_group():
    assert dict(COMPONENT_FIELDS) == {
        "body": ("pose", "velocity", "acceleration"),
        "controllers": (
            "pose",
            "trigger",
            "grip",
            "axis",
            "axis_click",
            "primary",
            "secondary",
        ),
        "hands": ("pose", "active"),
        "head": ("pose",),
        "motion_trackers": ("pose", "velocity", "acceleration"),
    }


def test_absent_selected_blocks_keep_legacy_all_getters_and_unselected_are_off():
    plan = AcquisitionPlan.from_input(("body", "controllers"))

    assert all(plan.fields["body"].values())
    assert all(plan.fields["controllers"].values())
    assert not any(plan.fields["hands"].values())
    assert not any(plan.fields["head"].values())
    assert not any(plan.fields["motion_trackers"].values())


def test_explicit_empty_or_null_blocks_use_conservative_defaults():
    plan = AcquisitionPlan.from_input(
        ("body", "controllers", "hands", "head", "motion_trackers"),
        {
            "body": None,
            "controllers": {},
            "hands": None,
            "head": {},
            "motion_trackers": None,
        },
    )

    assert plan.as_dict() == {
        "body": {"pose": True, "velocity": False, "acceleration": False},
        "controllers": {
            "pose": True,
            "trigger": False,
            "grip": False,
            "axis": False,
            "axis_click": False,
            "primary": False,
            "secondary": False,
        },
        "hands": {"pose": True, "active": True},
        "head": {"pose": True},
        "motion_trackers": {
            "pose": True,
            "velocity": False,
            "acceleration": False,
        },
    }


def test_plan_fields_are_complete_and_immutable():
    plan = AcquisitionPlan.from_input(("body",), {"body": {"pose": True}})

    with pytest.raises(TypeError):
        plan.fields["body"]["pose"] = False
    with pytest.raises(TypeError):
        plan.fields["other"] = {}


def test_load_config_preserves_absent_versus_explicit_null_field_blocks(tmp_path):
    config = load_config(
        _write_config(
            tmp_path / "teleop.yaml",
            """
input:
  components: [body, controllers, hands, head, motion_trackers]
  controllers:
  hands:
  motion_trackers:
processing:
  processors: []
safety:
  command_gate: always
""",
        )
    )

    # Body and Head were absent, so their selected legacy fields stay enabled.
    assert config.input_fields["body"] == {
        "pose": True,
        "velocity": True,
        "acceleration": True,
    }
    assert config.input_fields["head"] == {"pose": True}
    # These blocks were explicitly null and therefore use safe defaults.
    assert config.input_fields["controllers"]["pose"] is True
    assert config.input_fields["controllers"]["trigger"] is False
    assert config.input_fields["hands"] == {"pose": True, "active": True}
    assert config.input_fields["motion_trackers"] == {
        "pose": True,
        "velocity": False,
        "acceleration": False,
    }


def test_load_config_parses_every_component_field_block(tmp_path, monkeypatch):
    monkeypatch.setenv("READ_TRIGGER", "false")
    config = load_config(
        _write_config(
            tmp_path / "teleop.yaml",
            """
input:
  components: [body, controllers, hands, head, motion_trackers]
  body: {pose: true, velocity: false, acceleration: true}
  controllers:
    pose: true
    trigger: "${READ_TRIGGER}"
    grip: true
    axis: false
    axis_click: true
    primary: true
    secondary: true
  hands: {pose: false, active: true}
  head: {pose: true}
  motion_trackers: {pose: true, velocity: true, acceleration: false}
processing:
  processors: []
safety:
  command_gate: controller
""",
        )
    )

    assert config.input_fields == {
        "body": {"pose": True, "velocity": False, "acceleration": True},
        "controllers": {
            "pose": True,
            "trigger": False,
            "grip": True,
            "axis": False,
            "axis_click": True,
            "primary": True,
            "secondary": True,
        },
        "hands": {"pose": False, "active": True},
        "head": {"pose": True},
        "motion_trackers": {
            "pose": True,
            "velocity": True,
            "acceleration": False,
        },
    }
    assert config.body_input == config.input_fields["body"]
    assert config.acquisition_plan.as_dict() == config.input_fields


@pytest.mark.parametrize(
    ("components", "fields", "message"),
    [
        (("body",), {"controllers": {"pose": True}}, "require controllers"),
        (("body",), {"controllers": {"pose": False}}, None),
        (("controllers",), {"controllers": {"pose": False}}, "at least one"),
        (("body",), {"body": {"velocity": True, "pose": False}}, "velocity requires"),
        (
            ("motion_trackers",),
            {"motion_trackers": {"acceleration": True, "pose": False}},
            "acceleration requires",
        ),
        (("hands",), {"hands": {"pose": True, "active": False}}, "pose requires"),
        (("body",), {"body": {"veloctiy": False}}, "unsupported input.body"),
        (("body",), {"body": {"pose": 1}}, "must be true or false"),
        (("body",), {"body": False}, "input.body must be a mapping"),
    ],
)
def test_acquisition_plan_validates_fields_and_dependencies(
    components, fields, message
):
    if message is None:
        plan = AcquisitionPlan.from_input(components, fields)
        assert not plan.enabled("controllers", "pose")
        return
    with pytest.raises(TeleopValidationError, match=message):
        AcquisitionPlan.from_input(components, fields)


def test_body_input_constructor_alias_remains_compatible():
    config = TeleopConfig(
        processors=(),
        components=("body",),
        command_gate="always",
        body_input={"pose": True, "velocity": False},
    )

    assert config.body_input == {
        "pose": True,
        "velocity": False,
        "acceleration": False,
    }
    assert config.input_fields["body"] == config.body_input
    with pytest.raises(TypeError):
        config.input_fields["body"]["pose"] = False


def test_body_input_and_input_fields_must_have_the_same_canonical_value():
    equivalent = TeleopConfig(
        processors=(),
        components=("body",),
        command_gate="always",
        body_input={"pose": True},
        input_fields={
            "body": {
                "pose": True,
                "velocity": False,
                "acceleration": False,
            }
        },
    )
    assert equivalent.body_input == equivalent.input_fields["body"]

    with pytest.raises(TeleopValidationError, match="body_input conflicts"):
        TeleopConfig(
            processors=(),
            components=("body",),
            command_gate="always",
            body_input={"pose": True, "velocity": False},
            input_fields={"body": {"pose": True, "velocity": True}},
        )


def test_dataclasses_replace_preserves_normalized_input_aliases():
    original = TeleopConfig(
        processors=(),
        components=("body",),
        body_input={"pose": True},
    )

    updated = replace(original, rate_hz=60.0)

    assert updated.rate_hz == 60.0
    assert updated.input_fields == original.input_fields
    assert updated.body_input == original.body_input
    assert updated.acquisition_plan.as_dict() == original.acquisition_plan.as_dict()


def test_controller_command_gate_requires_component_and_both_buttons():
    with pytest.raises(TeleopValidationError, match="primary.*secondary"):
        TeleopConfig(
            processors=(),
            components=("body",),
            command_gate="controller",
            input_fields={"body": {"pose": True}},
        )

    with pytest.raises(TeleopValidationError, match="secondary"):
        TeleopConfig(
            processors=(),
            components=("body", "controllers"),
            command_gate="controller",
            input_fields={
                "body": {"pose": True},
                "controllers": {"pose": True, "primary": True},
            },
        )


def test_omitted_command_gate_tracks_whether_controllers_are_selected():
    body_only = TeleopConfig(processors=(), components=("body",))
    with_controllers = TeleopConfig(
        processors=(), components=("body", "controllers")
    )

    assert body_only.command_gate == "always"
    assert with_controllers.command_gate == "controller"


@pytest.mark.parametrize(
    ("wrist_source", "components", "input_fields", "message"),
    [
        (
            "controller",
            ("controllers",),
            {"controllers": {"pose": False, "primary": True}},
            "controllers.pose",
        ),
        (
            "hand",
            ("hands",),
            {"hands": {"pose": False, "active": True}},
            "hands.pose",
        ),
        (
            "controller",
            ("controllers",),
            {"controllers": {"pose": True}},
            "head.*input.components",
        ),
    ],
)
def test_arm_ik_requires_selected_wrist_and_recenter_fields(
    wrist_source, components, input_fields, message
):
    options = {
        "wrist_source": wrist_source,
        "recenter_head_translation": message.startswith("head"),
    }
    with pytest.raises(TeleopValidationError, match=message):
        TeleopConfig(
            processors=("roboparty_arm_ik",),
            processor_options={"roboparty_arm_ik": options},
            components=components,
            input_fields=input_fields,
            command_gate="always",
        )


def test_generic_supervision_requires_secondary_but_deploy_only_needs_primary():
    with pytest.raises(TeleopValidationError, match="secondary"):
        _supervised_config()

    config = _supervised_config(
        outputs=(
            {
                "type": "ros2_float_array",
                "processor": "rp1_gmr",
                "topic": "/tracking/current_reference",
                "qos": "reliable_history_21",
            },
        ),
        deploy=_deploy_options(),
    )
    assert config.deploy["enabled"] is True
    assert config.acquisition_plan.enabled("controllers", "primary") is True
    assert config.acquisition_plan.enabled("controllers", "secondary") is False


def test_visualization_layers_require_the_fields_they_read():
    with pytest.raises(TeleopValidationError, match="controllers.pose"):
        TeleopConfig(
            processors=(),
            components=("controllers",),
            input_fields={
                "controllers": {"pose": False, "primary": True}
            },
            command_gate="always",
            visualization={
                "enabled": True,
                "layers": {
                    "pico_body": False,
                    "pico_hands": False,
                    "pico_controllers": True,
                    "scaled_body": False,
                    "robot_reference": False,
                },
            },
        )


def test_pico_topics_require_the_full_fixed_controller_payload():
    with pytest.raises(TeleopValidationError, match="controllers.trigger"):
        TeleopConfig(
            processors=(),
            components=("controllers",),
            input_fields={
                "controllers": {
                    "pose": True,
                    "primary": True,
                    "secondary": True,
                }
            },
            command_gate="controller",
            pico_topics={"enabled": True},
        )


def test_load_config_rejects_unknown_component_field_block(tmp_path):
    path = _write_config(
        tmp_path / "teleop.yaml",
        """
input:
  components: [body]
  trackers: {pose: true}
processing:
  processors: []
safety:
  command_gate: always
""",
    )

    with pytest.raises(TeleopValidationError, match="unsupported input options"):
        load_config(path)


def test_shipped_teleop_profiles_explicitly_select_every_input_field():
    import yaml

    root = Path(__file__).resolve().parents[1]
    candidates = [root / "roboparty_teleop" / "default.yaml"]
    candidates.extend(sorted((root / "configs").rglob("*.yaml")))
    checked = []

    for path in candidates:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or "input" not in raw:
            continue
        input_config = raw["input"]
        assert isinstance(input_config, dict), path
        has_capture = "capture" in input_config
        capture_map = input_config.get("capture", input_config)
        prefix = "input.capture" if has_capture else "input"
        assert isinstance(capture_map, dict), f"{path}: {prefix} is not a map"
        for component, field_names in COMPONENT_FIELDS.items():
            assert component in capture_map, f"{path}: missing {prefix}.{component}"
            values = capture_map[component]
            assert isinstance(values, dict), f"{path}: {prefix}.{component} is not a map"
            assert set(values) == set(field_names), (
                f"{path}: {prefix}.{component} must explicitly list {field_names}"
            )
            assert all(isinstance(value, bool) for value in values.values()), path
        checked.append(path)

    assert checked
