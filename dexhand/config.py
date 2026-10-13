"""Standalone hand configuration, with no body-package dependencies."""

from pathlib import Path
import math

import yaml

from .hand_command import validate_preset


DEFAULT_CONFIG = Path(__file__).resolve().parent / "configs" / "teleop.yaml"


def load_parameters(path=DEFAULT_CONFIG, *, side, mode=None, grasp_scale=None):
    if side not in {"left", "right"}:
        raise ValueError(f"unsupported side: {side}")
    path = Path(path).expanduser().resolve()
    with path.open(encoding="utf-8") as stream:
        document = yaml.safe_load(stream)
    name = f"dexhand_teleop_{side}"
    if not isinstance(document, dict) or name not in document:
        raise ValueError(f"{path} must contain {name}.ros__parameters")
    values = dict(document[name]["ros__parameters"])
    unknown = set(values) - {
        "side", "controller_topic", "hand_pose_topic", "hand_active_topic", "mode_topic",
        "cmd_topic", "expected_frame_id", "input_mode", "enable_skeleton", "asset_root",
        "publish_hz", "input_timeout_ms", "transition_ms", "enable_grip_gesture",
        "deadzone", "grasp_scale", "preset_open", "preset_grasp", "preset_pinch",
        "counts_min", "counts_max",
    }
    if unknown:
        raise ValueError(f"unsupported hand parameters: {sorted(unknown)}")
    if values.get("side") != side:
        raise ValueError(f"{name}.side must be {side}")
    if mode is not None:
        values["input_mode"] = mode
    if grasp_scale is not None:
        values["grasp_scale"] = grasp_scale
    selected = values.get("input_mode", "controller")
    if selected not in {"controller", "skeleton"}:
        raise ValueError("input_mode must be controller or skeleton")
    if not isinstance(values.get("enable_skeleton", True), bool):
        raise ValueError("enable_skeleton must be true or false")
    if selected == "skeleton" and not values.get("enable_skeleton", True):
        raise ValueError("skeleton mode requires enable_skeleton: true")
    for key, default in {
        "controller_topic": f"/pico/controller/{side}/joy",
        "hand_pose_topic": f"/pico/hand/{side}/poses",
        "hand_active_topic": f"/pico/hand/{side}/active",
        "cmd_topic": f"/dexhand_{side}/cmd",
        "mode_topic": "/teleop/hand_mode",
    }.items():
        value = values.setdefault(key, default)
        if not isinstance(value, str) or not value.startswith("/"):
            raise ValueError(f"{key} must be an absolute ROS topic")
    if not isinstance(values.get("enable_grip_gesture", True), bool):
        raise ValueError("enable_grip_gesture must be true or false")
    bounds = {
        "publish_hz": (50.0, 0.0, None, False),
        "input_timeout_ms": (250.0, 0.0, None, True),
        "transition_ms": (300.0, 0.0, None, True),
        "grasp_scale": (1.0, 0.0, 1.0, False),
        "deadzone": (0.05, 0.0, 0.5, True),
    }
    for key, (default, lower, upper, inclusive) in bounds.items():
        value = float(values.get(key, default))
        if not math.isfinite(value) or value < lower or (not inclusive and value == lower) or (upper is not None and value > upper):
            raise ValueError(f"invalid {key}: {value}")
        values[key] = value
    if values["deadzone"] >= 0.5:
        raise ValueError("deadzone must be less than 0.5")
    lower = float(values.get("counts_min", 0))
    upper = float(values.get("counts_max", 10000))
    if not 0 <= lower < upper <= 10000:
        raise ValueError("counts range must be within [0, 10000]")
    values.update(counts_min=lower, counts_max=upper)
    for key in ("preset_open", "preset_grasp", "preset_pinch"):
        if key in values:
            validate_preset(key, values[key])
            values[key] = [float(value) for value in values[key]]
    if values.get("asset_root"):
        root = Path(values["asset_root"]).expanduser()
        values["asset_root"] = str((path.parent / root).resolve())
    return values
