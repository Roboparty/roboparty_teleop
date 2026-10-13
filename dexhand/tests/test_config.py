from pathlib import Path

import pytest
import yaml

from dexhand.config import DEFAULT_CONFIG, load_parameters


def test_bundled_defaults_and_overrides():
    for side in ("left", "right"):
        values = load_parameters(side=side)
        assert values["input_mode"] == "controller"
        assert values["cmd_topic"] == f"/dexhand_{side}/cmd"
        assert values["side"] == side
        assert load_parameters(side=side, mode="skeleton")["input_mode"] == "skeleton"
        assert load_parameters(side=side, grasp_scale=0.2)["grasp_scale"] == 0.2


@pytest.mark.parametrize("key,value", [
    ("input_timeout_ms", -1), ("publish_hz", 0), ("publish_hz", float("nan")),
    ("grasp_scale", 1.1), ("deadzone", 0.5), ("side", "right"),
    ("input_mode", "invalid"), ("enable_skeleton", "false"),
])
def test_rejects_invalid_parameters(tmp_path, key, value):
    document = yaml.safe_load(DEFAULT_CONFIG.read_text())
    document["dexhand_teleop_left"]["ros__parameters"][key] = value
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(document))
    with pytest.raises(ValueError):
        load_parameters(path, side="left")


def test_assets_resolve_relative_to_config(tmp_path):
    document = yaml.safe_load(DEFAULT_CONFIG.read_text())
    document["dexhand_teleop_left"]["ros__parameters"]["asset_root"] = "models"
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(document))
    assert Path(load_parameters(path, side="left")["asset_root"]) == tmp_path / "models"
