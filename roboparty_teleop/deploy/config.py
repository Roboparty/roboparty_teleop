"""Validation for the optional ``deploy`` YAML block."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..contract import TeleopValidationError
from ..processors.rp1_fk import resolve_rp1_layout


_RP1_28DOF_IDLE_PRESET: Mapping[str, tuple[float, ...]] = {
    "idle_root_position": (0.0, 0.0, 0.78),
    "idle_root_orientation": (1.0, 0.0, 0.0, 0.0),
    "idle_joint_position": (
        -0.1, 0.0, 0.0, -0.3, -0.2, 0.0,
         0.1, 0.0, 0.0,  0.3, -0.2, 0.0,
         0.0, 0.0,
         0.2, 0.2, 0.0, -1.2, 0.0, 0.0, 0.0,
        -0.2, -0.2, 0.0, 1.2, 0.0, 0.0, 0.0,
    ),
}

DEPLOY_IDLE_PRESETS: Mapping[str, Mapping[str, tuple[float, ...]]] = {
    "rp1_28dof_default": _RP1_28DOF_IDLE_PRESET,
    "rp1_28dof_stand": _RP1_28DOF_IDLE_PRESET,
}

_DEPLOY_KEYS = frozenset(
    {
        "enabled",
        "idle_preset",
        "idle_root_position",
        "idle_root_orientation",
        "idle_joint_position",
        "publish_joint_offsets",
        "publish_root_pitch_offset",
        "publish_root_height_offset",
        "transition_steps",
        "services",
        "start_service",
        "stop_service",
        "hand_stop",
    }
)
HAND_STOP_MODES = ("open", "hold")


def _float_tuple(value: Any, name: str, length: int) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise TeleopValidationError(f"deploy.{name} must contain {length} numbers")
    try:
        parsed = tuple(float(item) for item in value)
    except (TypeError, ValueError) as exc:
        raise TeleopValidationError(f"deploy.{name} must contain {length} numbers") from exc
    if any(item != item or item in {float("inf"), float("-inf")} for item in parsed):
        raise TeleopValidationError(f"deploy.{name} contains a non-finite value")
    return parsed


def _joint_offset_tuple(
    raw: Any,
    *,
    joint_names: Sequence[str],
) -> tuple[float, ...]:
    offsets = [0.0] * len(joint_names)
    if raw is None:
        return tuple(offsets)
    if not isinstance(raw, Mapping):
        raise TeleopValidationError("deploy.publish_joint_offsets must be a mapping")
    known = {name: index for index, name in enumerate(joint_names)}
    unknown = sorted(str(name) for name in raw if str(name) not in known)
    if unknown:
        raise TeleopValidationError(
            f"unsupported deploy.publish_joint_offsets joints: {unknown}"
        )
    for name, value in raw.items():
        try:
            offset = float(value)
        except (TypeError, ValueError) as exc:
            raise TeleopValidationError(
                "deploy.publish_joint_offsets values must be numbers"
            ) from exc
        if offset != offset or offset in {float("inf"), float("-inf")}:
            raise TeleopValidationError(
                "deploy.publish_joint_offsets contains a non-finite value"
            )
        offsets[known[str(name)]] = offset
    return tuple(offsets)


def _optional_float(value: Any, name: str, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise TeleopValidationError(f"deploy.{name} must be a number") from exc
    if parsed != parsed or parsed in {float("inf"), float("-inf")}:
        raise TeleopValidationError(f"deploy.{name} contains a non-finite value")
    return parsed


def validate_deploy_options(
    raw: Mapping[str, Any] | None,
    *,
    retarget: bool,
    outputs: Sequence[Mapping[str, Any] | Any],
    joint_count: int | None = None,
) -> dict[str, Any]:
    if raw is None:
        data: dict[str, Any] = {}
    elif not isinstance(raw, Mapping):
        raise TeleopValidationError("deploy must be a mapping")
    else:
        data = dict(raw)
    unknown = set(data) - _DEPLOY_KEYS
    if unknown:
        raise TeleopValidationError(f"unsupported deploy options: {sorted(unknown)}")
    preset = data.get("idle_preset")
    if preset is not None:
        if not isinstance(preset, str) or preset not in DEPLOY_IDLE_PRESETS:
            raise TeleopValidationError(
                f"unsupported deploy.idle_preset {preset!r}; allowed: {sorted(DEPLOY_IDLE_PRESETS)}"
            )
    if not data.get("enabled", False):
        return {"enabled": False}
    if preset is not None:
        preset_values = DEPLOY_IDLE_PRESETS[preset]
        for key in ("idle_root_position", "idle_root_orientation", "idle_joint_position"):
            if data.get(key) is None:
                data[key] = preset_values[key]
    if not retarget:
        raise TeleopValidationError("deploy.enabled requires processing.retarget: true")
    ros2_outputs = [
        output
        for output in outputs
        if isinstance(output, Mapping) and str(output.get("type")) == "ros2_float_array"
    ]
    if any(
        isinstance(output, Mapping) and str(output.get("type")) == "ros2_human_pose"
        for output in outputs
    ):
        raise TeleopValidationError(
            "deploy.enabled cannot feed ros2_human_pose: the stand pose exists only as robot joints"
        )
    if not ros2_outputs:
        raise TeleopValidationError("deploy.enabled requires a ros2_float_array output")
    qos = ros2_outputs[0].get("qos")
    if qos != "reliable_history_21":
        raise TeleopValidationError(
            "deploy.enabled requires ros2_float_array qos: reliable_history_21"
        )

    raw_joints = data.get("idle_joint_position")
    if not isinstance(raw_joints, (list, tuple)) or len(raw_joints) not in {24, 28}:
        raise TeleopValidationError("deploy.idle_joint_position must contain 24 or 28 joints")
    joints = _float_tuple(raw_joints, "idle_joint_position", len(raw_joints))
    if len(joints) != 28 and any(output.get("sparse5_topic") is not None for output in ros2_outputs):
        raise TeleopValidationError("sparse5 requires a 28-DoF RP1 deploy profile")
    if joint_count is not None and len(joints) != int(joint_count):
        raise TeleopValidationError(
            "deploy.idle_joint_position length does not match processor joint_count"
        )
    steps = int(data.get("transition_steps", 100))
    if steps < 0:
        raise TeleopValidationError("deploy.transition_steps cannot be negative")
    start_service = str(data.get("start_service", "start_teleop")).strip()
    stop_service = str(data.get("stop_service", "stop_teleop")).strip()
    if not start_service or not stop_service:
        raise TeleopValidationError("deploy start/stop service names cannot be empty")
    hand_stop = data.get("hand_stop", "open")
    if hand_stop not in HAND_STOP_MODES:
        raise TeleopValidationError(
            f"deploy.hand_stop must be one of {list(HAND_STOP_MODES)}, got {hand_stop!r}"
        )
    joint_names, _ = resolve_rp1_layout(joint_count=len(joints))
    return {
        "enabled": True,
        "idle_root_position": _float_tuple(data.get("idle_root_position"), "idle_root_position", 3),
        "idle_root_orientation": _float_tuple(
            data.get("idle_root_orientation"), "idle_root_orientation", 4
        ),
        "idle_joint_position": joints,
        "publish_joint_offsets": _joint_offset_tuple(
            data.get("publish_joint_offsets"),
            joint_names=joint_names,
        ),
        "publish_root_pitch_offset": _optional_float(
            data.get("publish_root_pitch_offset"),
            "publish_root_pitch_offset",
        ),
        "publish_root_height_offset": _optional_float(
            data.get("publish_root_height_offset"),
            "publish_root_height_offset",
        ),
        "transition_steps": steps,
        "services": bool(data.get("services", True)),
        "start_service": start_service,
        "stop_service": stop_service,
        "hand_stop": hand_stop,
    }
