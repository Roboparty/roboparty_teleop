"""YAML configuration for the transport-neutral teleop adapter."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

from .acquisition import AcquisitionPlan, COMPONENT_FIELDS, _SAFE_DEFAULTS
from .contract import BODY_JOINT_NAMES, TeleopValidationError
from .deploy.config import validate_deploy_options
from .paths import resolve_config_environment
from .pico_topics_names import resolve_topic_names
from .processors.body_skeleton import SKELETON_HUMAN_HEIGHT_M, build_skeleton
from .processors.rp1_fk import resolve_rp1_layout

RP1_BODY_PROCESSORS = frozenset({"rp1_gmr", "rp1_soma", "rp1_body"})
RP_HAND_PROCESSORS = frozenset({"rp_hand_left", "rp_hand_right"})
VALID_PROCESSORS = RP1_BODY_PROCESSORS | RP_HAND_PROCESSORS
DEFAULT_PROCESSORS = ("rp1_gmr",)
VALID_SOURCES = frozenset({"pico", "pnlink"})
_SOURCE_ALIASES = {"xrobot": "pico"}
VALID_RETARGETERS = frozenset({"gmr", "soma", "frax", "pn_mink", "none"})
VALID_HAND_RETARGETERS = frozenset({"controller", "dexpilot", "none"})
VALID_PUBLISH_MODES = frozenset({"fixed_rate", "event_driven"})
VALID_CHANNEL_NAMES = frozenset({"body", "left_hand", "right_hand"})
VALID_CHANNEL_RETARGETERS = frozenset(
    {"gmr", "pn_mink", "frax", "soma", "dexpilot", "controller", "none"}
)
VALID_CHANNEL_EXECUTIONS = frozenset({"inproc", "spawn", "external_python"})
_VALID_CHANNEL_FIELDS = frozenset(
    {"enabled", "retargeter", "execution", "timeout_ms", "options"}
)
_OPTION_B_CHANNEL_FIELDS = frozenset(
    {
        "enabled",
        "retargeter",
        "processor",
        "robot",
        "execution",
        "timeout_ms",
        "retarget",
        "options",
        "output",
        "outputs",
    }
)
_VALID_EXECUTION_FIELDS = frozenset(
    {"mode", "python", "timeout_ms", "startup_timeout_ms"}
)
_CHANNEL_ALLOWED_RETARGETERS = {
    "body": frozenset({"gmr", "pn_mink", "frax", "soma", "none"}),
    "left_hand": frozenset({"controller", "dexpilot", "none"}),
    "right_hand": frozenset({"controller", "dexpilot", "none"}),
}
_VALID_RUNTIME_KEYS = frozenset(
    {
        "publish_mode",
        "output_rate_hz",
        "startup_timeout_ms",
        "freshness_timeout_ms",
        "delayed_after_ms",
        "stale_after_ms",
        "hand_stale_after_ms",
        "stale_action",
        "rate_window_s",
        "controller_stop",
    }
)
# PN-Link announces every glove sample. PICO only shows that its cache changed,
# so a still hand needs a longer limit.
_HAND_STALE_AFTER_MS = {"pnlink": 300.0, "pico": 1000.0}
_PN_MINK_PACK_KEYS = (
    "calibration",
    "dt",
    "solver_backend",
    "verify_sha256",
    "timeout_ms",
    "startup_timeout_ms",
)
_SOMA_PACK_KEYS = (
    "robot",
    "calibration",
    "calibration_reference",
    "rest_pose",
    "python",
    "apply_feet_stabilizer",
    "clip_floor_snap",
    "foot_clamp_anti_float",
    "foot_clamp_anti_penetration",
    "persist_ik_solver",
)
_FRAX_PACK_KEYS = (
    "python",
    "urdf",
    "spheres",
    "ik_table",
    "iterations",
    "regularization",
    "shoulder_regularization",
    "wrist_regularization",
    "joint_limit_gain",
    "floor",
    "self_collision",
    "self_collision_rows",
)
_VALID_PN_INPUT_FIELDS = frozenset(
    {
        "local_ip",
        "local_port",
        "server_ip",
        "server_port",
        "network",
        "sdk_dir",
        "provider",
        "replay_path",
        "loop_replay",
        "position_scale",
        "native_axes",
        "auto_start_capture",
        "calibration_delay_s",
    }
)
_VALID_PN_MINK_FIELDS = frozenset(
    {
        "calibration",
        "robot_xml",
        "execution",
        "python",
        "dt",
        "solver_backend",
        "verify_sha256",
        "timeout_ms",
        "startup_timeout_ms",
    }
)
RETARGET_OUTPUT_TYPES = frozenset(
    {
        "sim2real_zmq",
        "sim2real_motion_zmq",
        "ros2_float_array",
        "ros2_ufo_latent",
        "ros2_dexhand",
        "ros2_human_pose",
    }
)
# ``retargeter: none`` has no robot joints; only these can carry its human pose.
HUMAN_POSE_OUTPUT_TYPES = frozenset({"ros2_human_pose", "zmq"})
DEFAULT_PICO_VISUALIZATION_LAYERS = {
    "pico_body": True,
    "pico_hands": True,
    "pico_controllers": True,
    "scaled_body": False,
    "robot_reference": False,
}
_SOMA_REQUIRED_KEYS = ("robot", "calibration", "python")
_FRAX_REQUIRED_KEYS = ("python", "urdf", "spheres")
_ENV_VARIABLE_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:-|-)([^}]*))?\}")
_RETARGET_ASSET_KEYS = frozenset({"robot_xml", "ik_config"})


def normalize_source(value: Any) -> str:
    """Normalize input.source, mapping legacy ``xrobot`` to ``pico``."""

    if not isinstance(value, str):
        raise TeleopValidationError(
            f"input.source must be one of {sorted(VALID_SOURCES)} "
            f"(legacy alias: 'xrobot'), got {value!r}"
        )
    normalized = value.strip().lower()
    normalized = _SOURCE_ALIASES.get(normalized, normalized)
    if normalized not in VALID_SOURCES:
        raise TeleopValidationError(
            f"input.source must be one of {sorted(VALID_SOURCES)} "
            f"(legacy alias: 'xrobot'), got {value!r}"
        )
    return normalized


def body_processor_names(processors: Sequence[str]) -> tuple[str, ...]:
    return tuple(name for name in processors if name in RP1_BODY_PROCESSORS)


def hand_processor_names(processors: Sequence[str]) -> tuple[str, ...]:
    return tuple(name for name in processors if name in RP_HAND_PROCESSORS)


def _config_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "false"}:
            return normalized == "true"
    raise TeleopValidationError(f"{name} must be true or false")


def resolve_retargeter(processor_name: str, options: Mapping[str, Any] | None = None) -> str:
    """Return ``gmr``, ``soma``, ``frax``, ``pn_mink`` or ``none`` for one body processor."""

    options = dict(options or {})
    explicit = options.get("retargeter")
    kind = None if explicit is None else str(explicit).strip().lower()
    if kind is not None and kind not in VALID_RETARGETERS:
        raise TeleopValidationError(
            f"retargeter must be gmr, soma, frax, pn_mink or none, got {explicit!r}"
        )
    if processor_name == "rp1_soma":
        if kind is not None and kind != "soma":
            raise TeleopValidationError("rp1_soma requires retargeter: soma")
        return "soma"
    if kind is None:
        return "gmr"
    return kind


def validate_gmr_options(options: Mapping[str, Any] | None) -> None:
    options = dict(options or {})
    missing = [
        key
        for key in _RETARGET_ASSET_KEYS
        if options.get(key) is None or (isinstance(options.get(key), str) and not str(options.get(key)).strip())
    ]
    if missing:
        raise TeleopValidationError(
            "gmr retargeter requires "
            + ", ".join(sorted(missing))
            + "; official GMR does not register RP1"
        )


def validate_soma_options(options: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = (options or {}).get("soma")
    if not isinstance(raw, Mapping):
        raise TeleopValidationError("soma retargeter requires a soma options mapping")
    soma = dict(raw)
    missing = [
        key
        for key in _SOMA_REQUIRED_KEYS
        if soma.get(key) is None or (isinstance(soma.get(key), str) and not str(soma.get(key)).strip())
    ]
    if missing:
        raise TeleopValidationError(
            "soma retargeter requires " + ", ".join(f"soma.{key}" for key in missing)
        )
    return soma


def validate_frax_options(options: Mapping[str, Any] | None) -> dict[str, Any]:
    """FRAX reuses the GMR IK JSON (``ik_config``) and adds its own worker paths."""

    options = dict(options or {})
    raw = options.get("frax")
    if not isinstance(raw, Mapping):
        raise TeleopValidationError("frax retargeter requires a frax options mapping")
    frax = dict(raw)

    def blank(value: Any) -> bool:
        return value is None or (isinstance(value, str) and not value.strip())

    missing = [f"frax.{key}" for key in _FRAX_REQUIRED_KEYS if blank(frax.get(key))]
    if blank(frax.get("ik_config")) and blank(options.get("ik_config")):
        missing.append("ik_config")
    if missing:
        raise TeleopValidationError("frax retargeter requires " + ", ".join(missing))
    return frax


def validate_pn_mink_options(options: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate options for the ``pn_mink`` body retargeter."""

    options = dict(options or {})
    raw = options.get("pn_mink")
    if raw is None:
        pn_mink: dict[str, Any] = {}
    elif isinstance(raw, Mapping):
        pn_mink = dict(raw)
    else:
        raise TeleopValidationError("pn_mink retargeter requires a pn_mink options mapping")

    unknown = set(pn_mink) - _VALID_PN_MINK_FIELDS
    if unknown:
        raise TeleopValidationError(
            f"unsupported pn_mink options: {sorted(unknown)}"
        )

    execution = pn_mink.get("execution", "inproc")
    if not isinstance(execution, str) or execution not in VALID_CHANNEL_EXECUTIONS:
        raise TeleopValidationError(
            f"pn_mink.execution must be one of {sorted(VALID_CHANNEL_EXECUTIONS)}, got {execution!r}"
        )
    pn_mink["execution"] = execution

    if execution == "external_python":
        py = pn_mink.get("python")
        if py is None or (isinstance(py, str) and not py.strip()):
            raise TeleopValidationError(
                "pn_mink.execution 'external_python' requires pn_mink.python"
            )

    if "calibration" in pn_mink:
        cal = pn_mink["calibration"]
        if cal is None or (isinstance(cal, str) and not cal.strip()):
            raise TeleopValidationError("pn_mink.calibration must be a non-empty path")

    if "dt" in pn_mink:
        raw_dt = pn_mink["dt"]
        if isinstance(raw_dt, bool):
            raise TeleopValidationError("pn_mink.dt must be a number in [0.001, 0.1]")
        try:
            dt = float(raw_dt)
        except (TypeError, ValueError) as exc:
            raise TeleopValidationError("pn_mink.dt must be a number in [0.001, 0.1]") from exc
        if not math.isfinite(dt) or not 0.001 <= dt <= 0.1:
            raise TeleopValidationError("pn_mink.dt must be in [0.001, 0.1]")
        pn_mink["dt"] = dt

    for timeout_key in ("timeout_ms", "startup_timeout_ms"):
        if timeout_key in pn_mink:
            raw_val = pn_mink[timeout_key]
            if isinstance(raw_val, bool):
                raise TeleopValidationError(f"pn_mink.{timeout_key} must be a positive number")
            try:
                val = float(raw_val)
            except (TypeError, ValueError) as exc:
                raise TeleopValidationError(
                    f"pn_mink.{timeout_key} must be a positive number"
                ) from exc
            if not math.isfinite(val) or val <= 0:
                raise TeleopValidationError(f"pn_mink.{timeout_key} must be positive")
            pn_mink[timeout_key] = val

    if "verify_sha256" in pn_mink:
        pn_mink["verify_sha256"] = _config_bool(
            pn_mink["verify_sha256"], "pn_mink.verify_sha256"
        )
    return pn_mink


def _validate_pn_input_options(raw_pn: Any) -> dict[str, Any]:
    if raw_pn is None:
        return {}
    if not isinstance(raw_pn, Mapping):
        raise TeleopValidationError("input.pn must be a mapping")
    pn = dict(raw_pn)
    unknown = set(pn) - _VALID_PN_INPUT_FIELDS
    if unknown:
        raise TeleopValidationError(f"unsupported input.pn options: {sorted(unknown)}")
    provider = str(pn.get("provider", "sdk")).strip().lower()
    if provider not in {"sdk", "jsonl"}:
        raise TeleopValidationError(
            f"input.pn.provider must be 'sdk' or 'jsonl', got {pn.get('provider')!r}"
        )
    pn["provider"] = provider
    if provider == "jsonl":
        replay_path = pn.get("replay_path")
        if replay_path is None or (isinstance(replay_path, str) and not replay_path.strip()):
            raise TeleopValidationError(
                "input.pn.provider 'jsonl' requires input.pn.replay_path"
            )
    if "network" in pn and pn["network"] is not None and not isinstance(pn["network"], Mapping):
        raise TeleopValidationError("input.pn.network must be a mapping")
    if not isinstance(pn.get("auto_start_capture", True), bool):
        raise TeleopValidationError("input.pn.auto_start_capture must be boolean")
    delay = pn.get("calibration_delay_s", 10.0)
    if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not 0 <= delay <= 120:
        raise TeleopValidationError("input.pn.calibration_delay_s must be between 0 and 120")
    return pn


def expand_config_value(value: Any, environ: Mapping[str, str] | None = None) -> Any:
    """Expand ``${VAR}``, ``${VAR:-default}``, and ``${VAR-default}`` placeholders."""

    environ = dict(environ if environ is not None else resolve_config_environment())

    def expand(item: Any) -> Any:
        if isinstance(item, str):
            missing: list[str] = []

            def replace(match: re.Match[str]) -> str:
                name, operator, default = match.group(1), match.group(2), match.group(3)
                if operator is None:
                    if name not in environ:
                        missing.append(name)
                        return match.group(0)
                    return environ[name]
                fallback = "" if default is None else default
                if operator == ":-":
                    return environ[name] if (name in environ and environ[name] != "") else fallback
                return environ[name] if name in environ else fallback

            result = _ENV_VARIABLE_PATTERN.sub(replace, item)
            if missing:
                raise TeleopValidationError(
                    f"undefined environment variable(s) in config: {', '.join(missing)}"
                )
            return os.path.expandvars(os.path.expanduser(result))
        if isinstance(item, list):
            return [expand(child) for child in item]
        if isinstance(item, Mapping):
            return {key: expand(child) for key, child in item.items()}
        return item

    return expand(value)


def _positive_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise TeleopValidationError(f"{name} must be a positive number")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise TeleopValidationError(f"{name} must be a positive number") from exc
    if not math.isfinite(parsed) or parsed <= 0:
        raise TeleopValidationError(f"{name} must be positive")
    return parsed


def _compile_option_b_body_options(
    entry: Mapping[str, Any],
    retargeter: str,
    retarget_opts: Mapping[str, Any],
    exec_mode: str,
    exec_cfg: Mapping[str, Any],
    *,
    has_explicit_execution: bool,
) -> dict[str, Any]:
    opts = dict(retarget_opts)
    opts["retargeter"] = retargeter
    if entry.get("robot") is not None and "target_robot" not in opts:
        opts["target_robot"] = entry["robot"]
    if retargeter == "pn_mink":
        raw_sub = opts.get("pn_mink")
        if raw_sub is None:
            opts.pop("pn_mink", None)
            sub: dict[str, Any] = {}
        elif isinstance(raw_sub, Mapping):
            sub = dict(opts.pop("pn_mink"))
        else:
            return opts
        for key in _PN_MINK_PACK_KEYS:
            if key in opts:
                sub[key] = opts.pop(key)
        if "execution" in opts:
            sub["execution"] = opts.pop("execution")
        if "python" in opts:
            sub["python"] = opts.pop("python")
        if has_explicit_execution:
            sub["execution"] = exec_mode
        else:
            sub.setdefault("execution", exec_mode)
        for key in ("python", "timeout_ms", "startup_timeout_ms"):
            if key in exec_cfg:
                sub[key] = exec_cfg[key]
        opts["pn_mink"] = sub
    elif retargeter == "soma":
        raw_sub = opts.get("soma")
        if raw_sub is None:
            opts.pop("soma", None)
            sub = {}
        elif isinstance(raw_sub, Mapping):
            sub = dict(opts.pop("soma"))
        else:
            return opts
        for key in _SOMA_PACK_KEYS:
            if key in opts:
                sub[key] = opts.pop(key)
        if "python" in exec_cfg:
            sub["python"] = exec_cfg["python"]
        opts["soma"] = sub
    elif retargeter == "frax":
        raw_sub = opts.get("frax")
        if raw_sub is None:
            opts.pop("frax", None)
            sub = {}
        elif isinstance(raw_sub, Mapping):
            sub = dict(opts.pop("frax"))
        else:
            return opts
        for key in _FRAX_PACK_KEYS:
            if key in opts:
                sub[key] = opts.pop(key)
        if "python" in exec_cfg:
            sub["python"] = exec_cfg["python"]
        opts["frax"] = sub
    return opts


def inspect_yaml_body_retarget(path: str | Path) -> dict[str, Any]:
    """Read body-retargeter fields from YAML without expanding environment variables."""

    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise RuntimeError("PyYAML is required to inspect teleop YAML configuration") from exc
    source = Path(path)
    with source.open("r", encoding="utf-8") as stream:
        data: Any = yaml.safe_load(stream)
    if data is None:
        data = {}
    if not isinstance(data, Mapping):
        raise TeleopValidationError("teleop config root must be a mapping")
    processing = data.get("processing") or {}
    processors = tuple(processing.get("processors") or ())
    names = body_processor_names(processors)
    if len(names) > 1:
        raise TeleopValidationError("only one RP1 body processor may be configured")
    if names:
        name = names[0]
        options = dict((processing.get("options") or {}).get(name) or {})
        kind = resolve_retargeter(name, options)
        return {
            "processor": name,
            "kind": kind,
            "soma": dict(options.get("soma") or {}),
            "frax": dict(options.get("frax") or {}),
            "pn_mink": dict(options.get("pn_mink") or {}),
            "robot_xml": options.get("robot_xml"),
            "ik_config": options.get("ik_config"),
        }
    channels = data.get("channels")
    if isinstance(channels, Mapping) and "body" in channels:
        raw_body = channels.get("body")
        if not isinstance(raw_body, Mapping) or raw_body.get("enabled", True) is False:
            return {
                "processor": None,
                "kind": None,
                "soma": {},
            }
        retarget_opts = raw_body.get("retarget")
        if retarget_opts is None:
            retarget_opts = raw_body.get("options")
        retarget_opts = dict(retarget_opts) if isinstance(retarget_opts, Mapping) else {}
        raw_outputs: list[Mapping[str, Any]] = []
        if isinstance(raw_body.get("output"), Mapping):
            raw_outputs = [raw_body["output"]]
        elif isinstance(raw_body.get("outputs"), (list, tuple)):
            raw_outputs = [o for o in raw_body["outputs"] if isinstance(o, Mapping)]
        explicit_retargeter = raw_body.get("retargeter")
        retargeter = (
            "gmr"
            if explicit_retargeter is None
            else str(explicit_retargeter).strip().lower()
        )
        raw_exec = raw_body.get("execution")
        exec_cfg: dict[str, Any] = {}
        if isinstance(raw_exec, Mapping):
            exec_mode = str(raw_exec.get("mode", "inproc"))
            if "python" in raw_exec:
                exec_cfg["python"] = raw_exec["python"]
            has_explicit_exec = True
        elif isinstance(raw_exec, str):
            exec_mode = raw_exec
            has_explicit_exec = True
        else:
            exec_mode = "inproc"
            has_explicit_exec = False
        processor_name = raw_body.get("processor")
        if not processor_name:
            if retargeter in {"pn_mink", "none"} or any(
                str(o.get("type")) == "ros2_ufo_latent" for o in raw_outputs
            ):
                processor_name = "rp1_body"
            else:
                processor_name = "rp1_gmr"
        else:
            processor_name = str(processor_name)
        options = _compile_option_b_body_options(
            raw_body,
            retargeter,
            retarget_opts,
            exec_mode,
            exec_cfg,
            has_explicit_execution=has_explicit_exec,
        )
        kind = resolve_retargeter(processor_name, options)
        return {
            "processor": processor_name,
            "kind": kind,
            "soma": dict(options.get("soma") or {}),
            "frax": dict(options.get("frax") or {}),
            "pn_mink": dict(options.get("pn_mink") or {}),
            "robot_xml": options.get("robot_xml"),
            "ik_config": options.get("ik_config"),
        }
    return {
        "processor": None,
        "kind": None,
        "soma": {},
    }


def _validate_configured_retargeter(
    processors: Sequence[str],
    processor_options: Mapping[str, Mapping[str, Any]],
) -> None:
    names = body_processor_names(processors)
    if len(names) > 1:
        raise TeleopValidationError("only one RP1 body processor may be configured")
    for name in names:
        options = dict(processor_options.get(name) or {})
        kind = resolve_retargeter(name, options)
        if kind == "soma":
            validate_soma_options(options)
        elif kind == "frax":
            validate_frax_options(options)
        elif kind == "pn_mink":
            validate_pn_mink_options(options)
        elif kind == "none":
            continue
        elif kind == "gmr":
            validate_gmr_options(options)
            if options.get("robot_height_target") is not None and (options.get("align_pelvis_xy_yaw", False)
                    or options.get("height_strategy", "none") != "none"):
                raise TeleopValidationError("robot_height_target owns height alignment; use align_pelvis_xy_yaw: false and height_strategy: none")
    for name in hand_processor_names(processors):
        raw_options = processor_options.get(name) or {}
        if not isinstance(raw_options, Mapping):
            raise TeleopValidationError(f"{name} options must be a mapping")
        options = dict(raw_options)
        retargeter = str(options.get("retargeter", "controller")).strip().lower()
        if retargeter not in VALID_HAND_RETARGETERS:
            raise TeleopValidationError(
                f"{name}.retargeter must be one of {sorted(VALID_HAND_RETARGETERS)}, got {options.get('retargeter')!r}"
            )
        execution = str(options.get("execution", "inproc")).strip().lower()
        if execution not in VALID_CHANNEL_EXECUTIONS:
            raise TeleopValidationError(
                f"{name}.execution must be one of {sorted(VALID_CHANNEL_EXECUTIONS)}, got {options.get('execution')!r}"
            )
        if retargeter == "dexpilot" and execution == "external_python":
            python = options.get("python")
            if python is None or (isinstance(python, str) and not python.strip()):
                raise TeleopValidationError(
                    f"{name}.execution 'external_python' requires {name}.python"
                )


def _validate_skeleton(
    processors: Sequence[str],
    processor_options: Mapping[str, Mapping[str, Any]],
    source: str,
) -> None:
    for name in body_processor_names(processors):
        options = processor_options.get(name) or {}
        try:
            skeleton = build_skeleton(options.get("skeleton"))
        except (KeyError, OSError, TypeError, ValueError) as exc:
            raise TeleopValidationError(f"{name}.skeleton: {exc}") from exc
        if skeleton is None:
            continue
        if source != "pico":
            raise TeleopValidationError(f"{name}.skeleton requires input.source: pico")
        kind = resolve_retargeter(name, options)
        joints, _bodies = resolve_rp1_layout(
            target_robot=options.get("target_robot"), joint_count=options.get("joint_count")
        )
        if kind in {"gmr", "frax"} and len(joints) == 28:
            height = options.get("actual_human_height", 1.75)
            if kind == "frax":
                height = (options.get("frax") or {}).get("human_height", height)
            if not math.isclose(float(height), SKELETON_HUMAN_HEIGHT_M):
                raise TeleopValidationError(
                    f"{name}.skeleton already fixes the operator's size; set actual_human_height "
                    f"to {SKELETON_HUMAN_HEIGHT_M:.2f}, not to the operator's height"
                )


def parse_teleop_visualization_layers(raw: Any) -> dict[str, bool] | None:
    """Return canonical teleop layers, or ``None`` when the YAML omitted them."""

    if raw is None or raw == {}:
        return None
    if not isinstance(raw, Mapping):
        raise TeleopValidationError("visualization.layers must be a mapping")
    try:
        from .visualization.config import TELEOP_LAYER_DEFAULTS, visualization_layers_from_mapping
    except ImportError as exc:  # pragma: no cover - package layout
        raise TeleopValidationError("visualization layers require roboparty_teleop.visualization") from exc
    try:
        layers = visualization_layers_from_mapping(raw, defaults=TELEOP_LAYER_DEFAULTS)
    except ValueError as exc:
        raise TeleopValidationError(str(exc)) from exc
    return {
        "pico_body": layers.pico_body,
        "pico_hands": layers.pico_hands,
        "pico_controllers": layers.pico_controllers,
        "scaled_body": layers.scaled_body,
        "robot_reference": layers.robot_reference,
    }


def _processor_asset_keys(processor_options: Mapping[str, Mapping[str, Any]]) -> set[str]:
    found: set[str] = set()
    for options in processor_options.values():
        if not isinstance(options, Mapping):
            continue
        found.update(key for key in _RETARGET_ASSET_KEYS if options.get(key))
    return found


def _require_acquisition_fields(
    plan: AcquisitionPlan,
    component: str,
    fields: Sequence[str],
    context: str,
) -> None:
    missing = [field for field in fields if not plan.enabled(component, field)]
    if missing:
        requirements = ", ".join(
            f"input.{component}.{field}: true" for field in missing
        )
        raise TeleopValidationError(f"{context} requires {requirements}")


def _validate_processor_components(
    processors: Sequence[str],
    processor_options: Mapping[str, Mapping[str, Any]],
    components: Sequence[str],
    acquisition_plan: AcquisitionPlan,
) -> None:
    selected = set(components)
    for name in body_processor_names(processors):
        if "body" not in selected:
            raise TeleopValidationError(
                f"{name} requires 'body' in input.components"
            )
        _require_acquisition_fields(
            acquisition_plan, "body", ("pose",), name
        )
    for name in hand_processor_names(processors):
        options = dict(processor_options.get(name) or {})
        retargeter = str(options.get("retargeter", "controller")).strip().lower()
        if retargeter == "controller":
            if "controllers" not in selected:
                raise TeleopValidationError(
                    f"{name} (retargeter='controller') requires 'controllers' in input.components"
                )
            _require_acquisition_fields(
                acquisition_plan,
                "controllers",
                ("trigger", "grip"),
                f"{name} controller retargeter",
            )
        elif retargeter == "dexpilot":
            if "hands" not in selected:
                raise TeleopValidationError(
                    f"{name} (retargeter='dexpilot') requires 'hands' in input.components"
                )
            _require_acquisition_fields(
                acquisition_plan,
                "hands",
                ("pose",),
                f"{name} dexpilot retargeter",
            )


def _validate_channels_config(
    raw_channels: Any,
    *,
    default_timeout_ms: float,
) -> dict[str, dict[str, Any]]:
    if raw_channels is None:
        return {}
    if not isinstance(raw_channels, Mapping):
        raise TeleopValidationError("channels must be a mapping")
    normalized: dict[str, dict[str, Any]] = {}
    for channel_name, raw_entry in raw_channels.items():
        if channel_name not in VALID_CHANNEL_NAMES:
            raise TeleopValidationError(
                f"unsupported channel {channel_name!r}; expected one of "
                f"{sorted(VALID_CHANNEL_NAMES)}"
            )
        if raw_entry is None:
            entry: dict[str, Any] = {}
        elif isinstance(raw_entry, Mapping):
            entry = dict(raw_entry)
        else:
            raise TeleopValidationError(
                f"channels.{channel_name} must be a mapping"
            )
        unknown_fields = set(entry) - _VALID_CHANNEL_FIELDS
        if unknown_fields:
            raise TeleopValidationError(
                f"unsupported channels.{channel_name} options: {sorted(unknown_fields)}"
            )
        enabled = entry.get("enabled", True)
        if type(enabled) is not bool:
            raise TeleopValidationError(
                f"channels.{channel_name}.enabled must be a boolean"
            )
        retargeter = entry.get("retargeter", "none")
        if (
            not isinstance(retargeter, str)
            or retargeter not in VALID_CHANNEL_RETARGETERS
        ):
            raise TeleopValidationError(
                f"channels.{channel_name}.retargeter must be one of "
                f"{sorted(VALID_CHANNEL_RETARGETERS)}, got {retargeter!r}"
            )
        execution = entry.get("execution", "inproc")
        if (
            not isinstance(execution, str)
            or execution not in VALID_CHANNEL_EXECUTIONS
        ):
            raise TeleopValidationError(
                f"channels.{channel_name}.execution must be one of "
                f"{sorted(VALID_CHANNEL_EXECUTIONS)}, got {execution!r}"
            )
        raw_timeout = entry.get("timeout_ms", default_timeout_ms)
        if isinstance(raw_timeout, bool):
            raise TeleopValidationError(
                f"channels.{channel_name}.timeout_ms must be a positive number"
            )
        try:
            timeout_ms = float(raw_timeout)
        except (TypeError, ValueError) as exc:
            raise TeleopValidationError(
                f"channels.{channel_name}.timeout_ms must be a positive number"
            ) from exc
        if not math.isfinite(timeout_ms) or timeout_ms <= 0:
            raise TeleopValidationError(
                f"channels.{channel_name}.timeout_ms must be positive"
            )
        raw_options = entry.get("options")
        if raw_options is None:
            options: dict[str, Any] = {}
        elif isinstance(raw_options, Mapping):
            options = dict(raw_options)
        else:
            raise TeleopValidationError(
                f"channels.{channel_name}.options must be a mapping"
            )
        normalized[channel_name] = {
            "enabled": enabled,
            "retargeter": retargeter,
            "execution": execution,
            "timeout_ms": timeout_ms,
            "options": options,
        }
    return normalized


@dataclass(frozen=True, slots=True)
class TeleopConfig:
    source: str = "pico"
    source_mode: str = "polling"
    rate_hz: float = 50.0
    freshness_timeout_ms: float = 200.0
    startup_timeout_ms: float = 5000.0
    components: tuple[str, ...] = ("head", "controllers", "hands", "body")
    body_input: Mapping[str, bool] | None = None
    input_fields: Mapping[str, Any] | None = None
    acquisition_plan: AcquisitionPlan = field(init=False, repr=False)
    processors: tuple[str, ...] = DEFAULT_PROCESSORS
    retarget: bool | None = None
    processor_options: Mapping[str, Mapping[str, Any]] = None
    outputs: tuple[Mapping[str, Any], ...] = ()
    body_joint_names: tuple[str, ...] = BODY_JOINT_NAMES
    position_units: str = "m"
    quaternion_order: str = "wxyz"
    supervision: Mapping[str, Any] = None
    visualization: Mapping[str, Any] = None
    pico_topics: Mapping[str, Any] = None
    deploy: Mapping[str, Any] = None
    control: Mapping[str, Any] = None
    channels: Mapping[str, Mapping[str, Any]] = None
    pn: Mapping[str, Any] = None

    @property
    def pnlink(self) -> Mapping[str, Any]:
        return self.pn

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", normalize_source(self.source))
        object.__setattr__(self, "pn", _validate_pn_input_options(self.pn))
        if self.rate_hz <= 0 or self.freshness_timeout_ms <= 0 or self.startup_timeout_ms <= 0:
            raise TeleopValidationError("rate_hz and safety timeouts must be positive")
        if self.position_units != "m":
            raise TeleopValidationError("position_units must be 'm'; SDK normalizers output metres")
        if self.quaternion_order != "wxyz":
            raise TeleopValidationError("quaternion_order must be 'wxyz'")
        if tuple(self.body_joint_names) != BODY_JOINT_NAMES:
            raise TeleopValidationError("body_joint_names must match the canonical 24-joint order")
        object.__setattr__(self, "body_joint_names", tuple(self.body_joint_names))
        if self.source_mode not in {"polling", "callback", "polling_callback"}:
            raise TeleopValidationError("source_mode must be polling, callback, or polling_callback")
        valid_components = {"head", "controllers", "hands", "body", "motion_trackers"}
        if set(self.components) - valid_components:
            raise TeleopValidationError("components contains an unsupported input")
        if set(self.processors) - VALID_PROCESSORS:
            raise TeleopValidationError("processors contains an unsupported processor")
        object.__setattr__(self, "components", tuple(self.components))
        if self.input_fields is None:
            raw_input_fields: dict[str, Any] = {}
        elif isinstance(self.input_fields, Mapping):
            raw_input_fields = dict(self.input_fields)
        else:
            raise TeleopValidationError("input_fields must be a mapping")
        if self.body_input is not None:
            if "body" in raw_input_fields:
                alias_body = AcquisitionPlan.from_input(
                    self.components, {"body": self.body_input}
                ).as_dict()["body"]
                configured_body = AcquisitionPlan.from_input(
                    self.components, {"body": raw_input_fields["body"]}
                ).as_dict()["body"]
                if alias_body != configured_body:
                    raise TeleopValidationError(
                        "body_input conflicts with input_fields.body"
                    )
            else:
                raw_input_fields["body"] = self.body_input
        acquisition_plan = AcquisitionPlan.from_input(
            self.components, raw_input_fields
        )
        normalized_input_fields = acquisition_plan.fields
        object.__setattr__(self, "acquisition_plan", acquisition_plan)
        object.__setattr__(self, "input_fields", normalized_input_fields)
        object.__setattr__(
            self,
            "body_input",
            normalized_input_fields["body"],
        )
        object.__setattr__(self, "processors", tuple(self.processors))
        object.__setattr__(self, "outputs", tuple(self.outputs or ()))
        processor_options = dict(self.processor_options or {})
        object.__setattr__(self, "processor_options", processor_options)
        _validate_processor_components(
            self.processors,
            self.processor_options,
            self.components,
            self.acquisition_plan,
        )
        _validate_configured_retargeter(self.processors, self.processor_options)
        _validate_skeleton(self.processors, self.processor_options, self.source)
        body_names = body_processor_names(self.processors)
        if self.retarget is None:
            retarget = bool(body_names)
        else:
            retarget = bool(self.retarget)
        object.__setattr__(self, "retarget", retarget)
        if retarget and not body_names:
            raise TeleopValidationError("retarget: true requires exactly one RP1 body processor")
        if not retarget and body_names:
            raise TeleopValidationError("retarget: false cannot configure an RP1 body processor")
        if not retarget:
            asset_keys = _processor_asset_keys(self.processor_options)
            if asset_keys:
                raise TeleopValidationError(
                    "retarget: false cannot set " + ", ".join(sorted(asset_keys))
                )
        output_types = {str(output.get("type")) for output in self.outputs if isinstance(output, Mapping)}
        if not retarget:
            blocked = sorted(output_types & RETARGET_OUTPUT_TYPES)
            if blocked:
                raise TeleopValidationError(
                    "retarget: false cannot configure retarget outputs: " + ", ".join(blocked)
                )
        human_only = bool(body_names) and (
            resolve_retargeter(body_names[0], self.processor_options.get(body_names[0]) or {})
            == "none"
        )
        for output in self.outputs:
            output_type, processor = str(output.get("type")), output.get("processor")
            if output_type == "ros2_human_pose" and processor not in body_names:
                raise TeleopValidationError(
                    "ros2_human_pose needs the body channel as its processor"
                )
            if (
                human_only
                and processor in body_names
                and output_type not in HUMAN_POSE_OUTPUT_TYPES
            ):
                raise TeleopValidationError(
                    f"retargeter: none has no robot joints and cannot feed {output_type}; "
                    "use ros2_human_pose"
                )
        supervision = dict(self.supervision or {})
        unknown_supervision = set(supervision) - {
            "enabled",
            "output_rate_hz",
            "delayed_after_ms",
            "stale_after_ms",
            "hand_stale_after_ms",
            "stale_action",
            "rate_window_s",
            "controller_stop",
            "publish_mode",
        }
        if unknown_supervision:
            raise TeleopValidationError(
                f"unsupported supervision options: {sorted(unknown_supervision)}"
            )
        if type(supervision.get("controller_stop", True)) is not bool:
            raise TeleopValidationError("supervision.controller_stop must be a boolean")
        publish_mode = supervision.get("publish_mode", "fixed_rate")
        if not isinstance(publish_mode, str) or publish_mode not in VALID_PUBLISH_MODES:
            raise TeleopValidationError(
                f"supervision.publish_mode must be one of {sorted(VALID_PUBLISH_MODES)}"
            )
        deploy_enabled = (
            isinstance(self.deploy, Mapping)
            and _config_bool(
                self.deploy.get("enabled", False), "deploy.enabled"
            )
        )
        if self.outputs and not _config_bool(
            supervision.get("enabled", True), "supervision.enabled"
        ):
            raise TeleopValidationError(
                "supervision cannot be disabled for a config with outputs"
            )
        # Every robot-bound output goes through the Supervisor.
        supervision["enabled"] = bool(self.outputs)
        if supervision["enabled"]:
            if not retarget:
                raise TeleopValidationError(
                    "outputs require an enabled body channel, which the Supervisor tracks"
                )
            non_hand_processors = [
                name for name in self.processors if name not in RP_HAND_PROCESSORS
            ]
            if len(non_hand_processors) != 1 or len(body_processor_names(self.processors)) != 1:
                raise TeleopValidationError(
                    "outputs require exactly one RP1 body processor"
                )
            if "body" not in self.components or (
                self.source == "pico" and "controllers" not in self.components
            ):
                raise TeleopValidationError(
                    "outputs require body and controllers components"
                )
            _require_acquisition_fields(
                self.acquisition_plan,
                "body",
                ("pose",),
                "output supervision",
            )
            if "controllers" in self.components:
                _require_acquisition_fields(
                    self.acquisition_plan,
                    "controllers",
                    ("primary",) if deploy_enabled else ("primary", "secondary"),
                    "output supervision",
                )
                if any(
                    str(
                        (self.processor_options.get(name) or {}).get("retargeter", "controller")
                    ).strip().lower() == "controller"
                    for name in hand_processor_names(self.processors)
                    if any(output.get("processor") == name for output in self.outputs)
                ):
                    # A steadily held trigger does not change; the pose always does.
                    _require_acquisition_fields(
                        self.acquisition_plan,
                        "controllers",
                        ("pose",),
                        "hand supervision with retargeter: controller",
                    )
        else:
            # Nothing is sent, so only the viewer's delay colours use these limits.
            freshness = float(self.freshness_timeout_ms)
            if not 0 < float(supervision.get("delayed_after_ms", freshness / 2.0)) < float(
                supervision.get("stale_after_ms", freshness)
            ) <= freshness:
                supervision.pop("delayed_after_ms", None)
                supervision.pop("stale_after_ms", None)
        output_rate = float(supervision.get("output_rate_hz", self.rate_hz))
        delayed = float(supervision.get("delayed_after_ms", self.freshness_timeout_ms / 2.0))
        stale = float(supervision.get("stale_after_ms", self.freshness_timeout_ms))
        rate_window = float(supervision.get("rate_window_s", 1.0))
        stale_action = str(supervision.get("stale_action", "stop"))
        if output_rate <= 0:
            raise TeleopValidationError("supervision output_rate_hz must be positive")
        if delayed <= 0 or stale <= delayed:
            raise TeleopValidationError(
                "supervision stale_after_ms must exceed positive delayed_after_ms"
            )
        if stale > self.freshness_timeout_ms:
            raise TeleopValidationError(
                "supervision stale_after_ms cannot exceed safety freshness_timeout_ms"
            )
        hand_stale = _positive_finite_float(
            supervision.get("hand_stale_after_ms", _HAND_STALE_AFTER_MS[self.source]),
            "supervision hand_stale_after_ms",
        )
        if rate_window <= 0:
            raise TeleopValidationError("supervision rate_window_s must be positive")
        if stale_action not in {"stop", "hold_last"}:
            raise TeleopValidationError(
                "supervision stale_action must be stop or hold_last"
            )
        supervision.update(
            output_rate_hz=output_rate,
            delayed_after_ms=delayed,
            stale_after_ms=stale,
            hand_stale_after_ms=hand_stale,
            stale_action=stale_action,
            rate_window_s=rate_window,
        )
        object.__setattr__(self, "supervision", supervision)
        visualization = dict(self.visualization or {})
        unknown_visualization = set(visualization) - {
            "enabled",
            "robot_config",
            "render_hz",
            "required",
            "port",
            "layers",
        }
        if unknown_visualization:
            raise TeleopValidationError(
                f"unsupported visualization options: {sorted(unknown_visualization)}"
            )
        layers = parse_teleop_visualization_layers(visualization.get("layers"))
        if visualization.get("enabled", False):
            if float(visualization.get("render_hz", 30.0)) <= 0:
                raise TeleopValidationError("visualization render_hz must be positive")
            if visualization.get("port") is not None:
                port = int(visualization["port"])
                if not 0 <= port <= 65535:
                    raise TeleopValidationError("visualization port must be in [0, 65535]")
                visualization["port"] = port
            if layers is None and not retarget:
                layers = dict(DEFAULT_PICO_VISUALIZATION_LAYERS)
            if layers is None:
                if not visualization.get("robot_config"):
                    raise TeleopValidationError(
                        "enabled visualization with retarget requires robot_config or explicit layers"
                    )
                if "body" not in self.components or not body_names:
                    raise TeleopValidationError(
                        "RP1 visualization requires the body component and exactly one RP1 body processor"
                    )
                _require_acquisition_fields(
                    self.acquisition_plan,
                    "body",
                    ("pose",),
                    "RP1 visualization",
                )
            else:
                if not any(layers.values()):
                    raise TeleopValidationError("enabled visualization requires at least one layer")
                if (layers["scaled_body"] or layers["robot_reference"]) and not retarget:
                    raise TeleopValidationError(
                        "scaled_body and robot_reference require processing.retarget: true"
                    )
                if (layers["scaled_body"] or layers["robot_reference"]) and human_only:
                    raise TeleopValidationError(
                        "retargeter: none cannot show the scaled_body or robot_reference layer"
                    )
                if layers["robot_reference"] and not visualization.get("robot_config"):
                    raise TeleopValidationError("robot_reference requires visualization.robot_config")
                layer_components = (
                    ("pico_body", "body"),
                    ("pico_hands", "hands"),
                    ("pico_controllers", "controllers"),
                )
                missing = [
                    f"{layer} requires the {component} component"
                    for layer, component in layer_components
                    if layers[layer] and component not in self.components
                ]
                if missing:
                    raise TeleopValidationError("; ".join(missing))
                if (
                    layers["pico_body"]
                    or layers["scaled_body"]
                    or layers["robot_reference"]
                ):
                    _require_acquisition_fields(
                        self.acquisition_plan,
                        "body",
                        ("pose",),
                        "visualization Body layers",
                    )
                if layers["pico_hands"]:
                    _require_acquisition_fields(
                        self.acquisition_plan,
                        "hands",
                        ("pose", "active"),
                        "visualization pico_hands layer",
                    )
                if layers["pico_controllers"]:
                    _require_acquisition_fields(
                        self.acquisition_plan,
                        "controllers",
                        ("pose",),
                        "visualization pico_controllers layer",
                    )
                visualization["layers"] = layers
            if visualization.get("robot_config") and not retarget:
                raise TeleopValidationError("retarget: false cannot set visualization.robot_config")
            visualization["enabled"] = True
            visualization["render_hz"] = float(visualization.get("render_hz", 30.0))
            visualization["required"] = bool(visualization.get("required", False))
        elif visualization.get("robot_config") and not retarget:
            raise TeleopValidationError("retarget: false cannot set visualization.robot_config")
        object.__setattr__(self, "visualization", visualization)
        pico_topics = dict(self.pico_topics or {})
        unknown_pico_topics = set(pico_topics) - {"enabled", "required", "topics"}
        if unknown_pico_topics:
            raise TeleopValidationError(
                f"unsupported pico_topics options: {sorted(unknown_pico_topics)}"
            )
        raw_topics = pico_topics.get("topics") or {}
        if raw_topics and not isinstance(raw_topics, Mapping):
            raise TeleopValidationError("pico_topics.topics must be a mapping")
        try:
            topics = resolve_topic_names(raw_topics)
        except ValueError as exc:
            raise TeleopValidationError(str(exc)) from exc
        pico_topics_enabled = bool(pico_topics.get("enabled", False))
        if pico_topics_enabled:
            topic_requirements = {
                "body": ("pose",),
                "hands": ("pose", "active"),
                "controllers": COMPONENT_FIELDS["controllers"],
            }
            for component, required_fields in topic_requirements.items():
                if component in self.components:
                    _require_acquisition_fields(
                        self.acquisition_plan,
                        component,
                        required_fields,
                        f"pico_topics for {component}",
                    )
        object.__setattr__(
            self,
            "pico_topics",
            {
                "enabled": pico_topics_enabled,
                "required": bool(pico_topics.get("required", False)),
                "topics": topics,
            },
        )
        joint_count = None
        for name in body_names:
            raw_count = (self.processor_options.get(name) or {}).get("joint_count")
            if raw_count is not None:
                joint_count = int(raw_count)
        object.__setattr__(
            self,
            "deploy",
            validate_deploy_options(
                self.deploy,
                retarget=retarget,
                outputs=self.outputs,
                joint_count=joint_count,
            ),
        )
        object.__setattr__(
            self,
            "control",
            validate_control_options(
                self.control,
                supervision_enabled=bool(self.outputs),
                outputs=self.outputs,
            ),
        )
        if (
            self.control["enabled"]
            and self.source == "pico"
            and not supervision.get("controller_stop", True)
        ):
            raise TeleopValidationError("control.enabled requires runtime.controller_stop: true for PICO")
        object.__setattr__(
            self,
            "channels",
            _validate_channels_config(
                self.channels,
                default_timeout_ms=float(self.freshness_timeout_ms),
            ),
        )


def _parse_input_capture(
    raw_capture: Any,
) -> tuple[tuple[str, ...], dict[str, dict[str, bool]]]:
    if not isinstance(raw_capture, Mapping):
        raise TeleopValidationError("input.capture must be a mapping")
    unknown_components = set(raw_capture) - set(COMPONENT_FIELDS)
    if unknown_components:
        raise TeleopValidationError(
            f"unsupported input.capture component(s): {sorted(unknown_components)}; "
            f"allowed: {sorted(COMPONENT_FIELDS)}"
        )
    parsed: dict[str, dict[str, bool]] = {}
    for component, spec in raw_capture.items():
        field_names = COMPONENT_FIELDS[component]
        if spec is None or spec is False:
            parsed[component] = {field: False for field in field_names}
        elif spec is True:
            safe = _SAFE_DEFAULTS[component]
            parsed[component] = {field: (field in safe) for field in field_names}
        elif isinstance(spec, Mapping):
            unknown_fields = set(spec) - set(field_names)
            if unknown_fields:
                raise TeleopValidationError(
                    f"unsupported input.capture.{component} field(s): "
                    f"{sorted(unknown_fields)}; allowed: {list(field_names)}"
                )
            parsed[component] = {
                field: _config_bool(
                    spec.get(field, False),
                    f"input.capture.{component}.{field}",
                )
                for field in field_names
            }
        elif isinstance(spec, (list, tuple)):
            enabled_fields: set[str] = set()
            for item in spec:
                if not isinstance(item, str) or item not in field_names:
                    raise TeleopValidationError(
                        f"unsupported input.capture.{component} field {item!r}; "
                        f"allowed: {list(field_names)}"
                    )
                enabled_fields.add(item)
            parsed[component] = {
                field: (field in enabled_fields) for field in field_names
            }
        else:
            raise TeleopValidationError(
                f"input.capture.{component} must be a mapping, list of field names, or boolean"
            )
    active_components = tuple(
        comp for comp in raw_capture if any(parsed[comp].values())
    )
    for component, field_names in COMPONENT_FIELDS.items():
        if component not in parsed:
            parsed[component] = {field: False for field in field_names}
    return active_components, parsed


def _is_option_b_channels(data: Mapping[str, Any]) -> bool:
    if "channels" not in data:
        return False
    if "processing" not in data:
        return True
    raw_channels = data.get("channels")
    if not isinstance(raw_channels, Mapping):
        return False
    rich_keys = ("output", "outputs", "retarget", "robot", "processor")
    for entry in raw_channels.values():
        if not isinstance(entry, Mapping):
            continue
        if any(key in entry for key in rich_keys) or isinstance(
            entry.get("execution"), Mapping
        ):
            return True
    return False


def _retire_old_keys(data: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Remove settings the Supervisor replaced, so old YAML files still load.

    Return the ignored settings, and those among them that asked for output
    without the Supervisor. The latter are an error for a config with outputs.
    """

    notes: list[str] = []
    unsafe: list[str] = []

    def take(block: str | None, key: str) -> Any:
        if block is None:
            return data.pop(key, None)
        raw = data.get(block)
        if not isinstance(raw, Mapping) or key not in raw:
            return None
        data[block] = {name: value for name, value in raw.items() if name != key}
        return raw[key]

    for block in ("runtime", "safety", None):
        gate = take(block, "command_gate")
        if gate is None:
            continue
        name = "command_gate" if block is None else f"{block}.command_gate"
        if gate not in {"always", "controller"}:
            raise TeleopValidationError(f"{name} must be controller or always")
        if gate == "controller":
            unsafe.append(f"{name}: controller")
        notes.append(f"{name}: {gate}")
    for block, key in (("runtime", "supervision"), ("supervision", "enabled")):
        enabled = take(block, key)
        if enabled is None:
            continue
        name = f"{block}.{key}"
        if not _config_bool(enabled, name):
            unsafe.append(f"{name}: false")
        notes.append(f"{name}: {str(enabled).lower()}")
    timeout = take("deploy", "source_timeout_ms")
    if timeout is not None:
        notes.append(f"deploy.source_timeout_ms: {timeout}")
    return notes, unsafe


def _lower_runtime_block(
    raw_runtime: Any,
    *,
    source: str,
    values: dict[str, Any],
) -> None:
    if raw_runtime is None:
        runtime: dict[str, Any] = {}
    elif isinstance(raw_runtime, Mapping):
        runtime = dict(raw_runtime)
    else:
        raise TeleopValidationError("runtime must be a mapping")
    unknown = set(runtime) - _VALID_RUNTIME_KEYS
    if unknown:
        raise TeleopValidationError(
            f"unsupported runtime options: {sorted(unknown)}; "
            f"allowed: {sorted(_VALID_RUNTIME_KEYS)}"
        )
    values["startup_timeout_ms"] = runtime.get(
        "startup_timeout_ms", values.get("startup_timeout_ms", 5000.0)
    )
    if "freshness_timeout_ms" in runtime and runtime["freshness_timeout_ms"] is not None:
        values["freshness_timeout_ms"] = runtime["freshness_timeout_ms"]
    elif "stale_after_ms" in runtime and runtime["stale_after_ms"] is not None:
        values["freshness_timeout_ms"] = runtime["stale_after_ms"]
    else:
        values["freshness_timeout_ms"] = values.get("freshness_timeout_ms", 200.0)

    publish_mode: str | None = None
    if "publish_mode" in runtime:
        raw_pm = runtime["publish_mode"]
        if not isinstance(raw_pm, str) or raw_pm not in VALID_PUBLISH_MODES:
            raise TeleopValidationError(
                f"runtime.publish_mode must be one of {sorted(VALID_PUBLISH_MODES)}, got {raw_pm!r}"
            )
        publish_mode = raw_pm

    if "controller_stop" in runtime:
        if type(runtime["controller_stop"]) is not bool:
            raise TeleopValidationError("runtime.controller_stop must be a boolean")

    supervision: dict[str, Any] = {}
    for key in (
        "output_rate_hz",
        "delayed_after_ms",
        "stale_after_ms",
        "hand_stale_after_ms",
        "stale_action",
        "rate_window_s",
    ):
        if key in runtime and runtime[key] is not None:
            supervision[key] = runtime[key]
    if publish_mode is not None and publish_mode != "fixed_rate":
        supervision["publish_mode"] = publish_mode
    if "controller_stop" in runtime:
        effective_controller_stop = runtime["controller_stop"]
    else:
        effective_controller_stop = source != "pnlink"
    if effective_controller_stop is False:
        supervision["controller_stop"] = False
    values["supervision"] = supervision


def _compile_option_b_channels(
    raw_channels: Any,
    *,
    default_timeout_ms: float,
    explicit_retarget: Any = None,
) -> tuple[
    tuple[str, ...],
    dict[str, dict[str, Any]],
    tuple[dict[str, Any], ...],
    dict[str, dict[str, Any]],
]:
    if raw_channels is None:
        return (), {}, (), {}
    if not isinstance(raw_channels, Mapping):
        raise TeleopValidationError("channels must be a mapping")
    if not raw_channels:
        return (), {}, (), {}

    compiled_processors: list[str] = []
    compiled_processor_options: dict[str, dict[str, Any]] = {}
    compiled_outputs: list[dict[str, Any]] = []
    compiled_channels: dict[str, dict[str, Any]] = {}

    for ch_name, raw_entry in raw_channels.items():
        if ch_name not in VALID_CHANNEL_NAMES:
            raise TeleopValidationError(
                f"unsupported channel {ch_name!r}; expected one of "
                f"{sorted(VALID_CHANNEL_NAMES)}"
            )
        if raw_entry is None:
            entry: dict[str, Any] = {}
        elif isinstance(raw_entry, Mapping):
            entry = dict(raw_entry)
        else:
            raise TeleopValidationError(f"channels.{ch_name} must be a mapping")

        unknown = set(entry) - _OPTION_B_CHANNEL_FIELDS
        if unknown:
            raise TeleopValidationError(
                f"unsupported channels.{ch_name} options: {sorted(unknown)}"
            )

        enabled = entry.get("enabled", True)
        if type(enabled) is not bool:
            raise TeleopValidationError(
                f"channels.{ch_name}.enabled must be a boolean"
            )

        if "retargeter" not in entry or entry["retargeter"] is None:
            if ch_name in {"left_hand", "right_hand"}:
                retargeter = "controller"
            else:
                retargeter = "none" if explicit_retarget is False else "gmr"
        else:
            retargeter = entry["retargeter"]
            allowed_retargeters = _CHANNEL_ALLOWED_RETARGETERS[ch_name]
            if (
                not isinstance(retargeter, str)
                or retargeter not in VALID_CHANNEL_RETARGETERS
                or retargeter not in allowed_retargeters
            ):
                raise TeleopValidationError(
                    f"channels.{ch_name}.retargeter must be one of "
                    f"{sorted(allowed_retargeters)}, got {retargeter!r}"
                )

        has_explicit_execution = "execution" in entry and entry["execution"] is not None
        exec_cfg: dict[str, Any] = {}
        if not has_explicit_execution:
            exec_mode = "inproc"
        elif isinstance(entry["execution"], str):
            exec_mode = entry["execution"]
            if exec_mode not in VALID_CHANNEL_EXECUTIONS:
                raise TeleopValidationError(
                    f"channels.{ch_name}.execution must be one of "
                    f"{sorted(VALID_CHANNEL_EXECUTIONS)}, got {exec_mode!r}"
                )
        elif isinstance(entry["execution"], Mapping):
            raw_exec = dict(entry["execution"])
            unknown_exec = set(raw_exec) - _VALID_EXECUTION_FIELDS
            if unknown_exec:
                raise TeleopValidationError(
                    f"unsupported channels.{ch_name}.execution options: {sorted(unknown_exec)}"
                )
            exec_mode = raw_exec.get("mode", "inproc")
            if not isinstance(exec_mode, str) or exec_mode not in VALID_CHANNEL_EXECUTIONS:
                raise TeleopValidationError(
                    f"channels.{ch_name}.execution.mode must be one of "
                    f"{sorted(VALID_CHANNEL_EXECUTIONS)}, got {exec_mode!r}"
                )
            if "python" in raw_exec:
                py = raw_exec["python"]
                if not isinstance(py, str) or not py.strip():
                    raise TeleopValidationError(
                        f"channels.{ch_name}.execution.python must be a non-empty string"
                    )
                exec_cfg["python"] = py
            for tkey in ("timeout_ms", "startup_timeout_ms"):
                if tkey in raw_exec and raw_exec[tkey] is not None:
                    exec_cfg[tkey] = _positive_finite_float(
                        raw_exec[tkey], f"channels.{ch_name}.execution.{tkey}"
                    )
        else:
            raise TeleopValidationError(
                f"channels.{ch_name}.execution must be a string or mapping"
            )

        if "retarget" in entry and "options" in entry:
            raise TeleopValidationError(
                f"channels.{ch_name} cannot specify both 'retarget' and 'options'"
            )
        opts_key = "retarget" if "retarget" in entry else "options"
        raw_retarget_opts = entry.get(opts_key)
        if raw_retarget_opts is None:
            retarget_opts: dict[str, Any] = {}
        elif isinstance(raw_retarget_opts, Mapping):
            retarget_opts = dict(raw_retarget_opts)
        else:
            raise TeleopValidationError(
                f"channels.{ch_name}.{opts_key} must be a mapping"
            )

        if "output" in entry and "outputs" in entry:
            raise TeleopValidationError(
                f"channels.{ch_name} cannot specify both 'output' and 'outputs'"
            )

        if "timeout_ms" in exec_cfg:
            timeout_ms = exec_cfg["timeout_ms"]
        elif "timeout_ms" in entry and entry["timeout_ms"] is not None:
            timeout_ms = _positive_finite_float(
                entry["timeout_ms"], f"channels.{ch_name}.timeout_ms"
            )
        else:
            timeout_ms = float(default_timeout_ms)

        compiled_channels[ch_name] = {
            "enabled": enabled,
            "retargeter": retargeter,
            "execution": exec_mode,
            "timeout_ms": timeout_ms,
            "options": dict(retarget_opts),
        }

        if not enabled:
            continue

        if "output" in entry:
            raw_out = entry["output"]
            if raw_out is None:
                ch_outputs: list[dict[str, Any]] = []
            elif isinstance(raw_out, Mapping):
                ch_outputs = [dict(raw_out)]
            else:
                raise TeleopValidationError(
                    f"channels.{ch_name}.output must be a mapping"
                )
        elif "outputs" in entry:
            raw_outs = entry["outputs"]
            if raw_outs is None:
                ch_outputs = []
            elif isinstance(raw_outs, (list, tuple)):
                ch_outputs = []
                for idx, item in enumerate(raw_outs):
                    if not isinstance(item, Mapping):
                        raise TeleopValidationError(
                            f"channels.{ch_name}.outputs[{idx}] must be a mapping"
                        )
                    ch_outputs.append(dict(item))
            else:
                raise TeleopValidationError(
                    f"channels.{ch_name}.outputs must be a list of mappings"
                )
        else:
            ch_outputs = []

        if entry.get("processor"):
            processor_name = str(entry["processor"])
        elif ch_name == "body":
            if retargeter in {"pn_mink", "none"} or any(
                str(out.get("type")) == "ros2_ufo_latent" for out in ch_outputs
            ):
                processor_name = "rp1_body"
            else:
                processor_name = "rp1_gmr"
        elif ch_name == "left_hand":
            processor_name = "rp_hand_left"
        else:
            processor_name = "rp_hand_right"

        compiled_processors.append(processor_name)

        if ch_name == "body":
            compiled_opts = _compile_option_b_body_options(
                entry,
                retargeter,
                retarget_opts,
                exec_mode,
                exec_cfg,
                has_explicit_execution=has_explicit_execution,
            )
        else:
            compiled_opts = dict(retarget_opts)
            compiled_opts["retargeter"] = retargeter
            compiled_opts["execution"] = exec_mode
            for key in ("python", "timeout_ms", "startup_timeout_ms"):
                if key in exec_cfg:
                    compiled_opts[key] = exec_cfg[key]

        compiled_processor_options[processor_name] = compiled_opts

        for out in ch_outputs:
            if not out.get("processor"):
                out["processor"] = processor_name
            compiled_outputs.append(out)

    return (
        tuple(compiled_processors),
        compiled_processor_options,
        tuple(compiled_outputs),
        compiled_channels,
    )


def _auto_derive_capture(
    *,
    processors: Sequence[str],
    processor_options: Mapping[str, Mapping[str, Any]],
    has_outputs: bool,
    visualization: Mapping[str, Any] | None,
    pico_topics: Mapping[str, Any] | None,
    deploy: Mapping[str, Any] | None,
    control: Mapping[str, Any] | None,
    source: str,
    retarget: bool,
) -> tuple[tuple[str, ...], dict[str, dict[str, bool]]]:
    derived: dict[str, set[str]] = {comp: set() for comp in COMPONENT_FIELDS}

    if body_processor_names(processors):
        derived["body"].add("pose")

    for name in hand_processor_names(processors):
        opts = dict(processor_options.get(name) or {})
        retargeter = str(opts.get("retargeter", "controller")).strip().lower()
        if retargeter == "controller":
            derived["controllers"].update(("trigger", "grip"))
            if has_outputs:
                derived["controllers"].add("pose")
        elif retargeter == "dexpilot":
            derived["hands"].update(("pose", "active"))

    deploy_enabled = isinstance(deploy, Mapping) and _config_bool(
        deploy.get("enabled", False), "deploy.enabled"
    )
    if has_outputs:
        derived["body"].add("pose")
        if source == "pico":
            derived["controllers"].add("primary")
            if (control or {}).get("enabled"):
                derived["controllers"].update(("secondary", "axis_click"))
            if not deploy_enabled:
                derived["controllers"].add("secondary")

    vis_enabled = isinstance(visualization, Mapping) and bool(visualization.get("enabled", False))
    if vis_enabled:
        layers = parse_teleop_visualization_layers(visualization.get("layers"))
        if layers is None and not retarget:
            layers = dict(DEFAULT_PICO_VISUALIZATION_LAYERS)
        if layers is None:
            derived["body"].add("pose")
        else:
            if (
                layers.get("pico_body")
                or layers.get("scaled_body")
                or layers.get("robot_reference")
            ):
                derived["body"].add("pose")
            if layers.get("pico_hands"):
                derived["hands"].update(("pose", "active"))
            if layers.get("pico_controllers"):
                derived["controllers"].add("pose")

    if has_outputs and derived["controllers"]:
        derived["controllers"].add("primary")
        if not deploy_enabled:
            derived["controllers"].add("secondary")

    pt_enabled = isinstance(pico_topics, Mapping) and bool(pico_topics.get("enabled", False))
    if pt_enabled:
        if derived["body"]:
            derived["body"].add("pose")
        if derived["hands"]:
            derived["hands"].update(("pose", "active"))
        if derived["controllers"]:
            derived["controllers"].update(COMPONENT_FIELDS["controllers"])

    order = ("head", "body", "controllers", "hands", "motion_trackers")
    active_components = tuple(comp for comp in order if derived[comp])
    input_fields = {
        comp: {field: (field in derived[comp]) for field in field_names}
        for comp, field_names in COMPONENT_FIELDS.items()
    }
    return active_components, input_fields


def _to_plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _to_plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_to_plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_to_plain(v) for v in value)
    return value


def config_to_effective_dict(config: TeleopConfig) -> dict[str, Any]:
    """Return a plain-Python Option B dict of the complete effective configuration."""

    input_dict: dict[str, Any] = {
        "source": config.source,
        "mode": config.source_mode,
        "rate_hz": float(config.rate_hz),
        "capture": config.acquisition_plan.as_dict(),
    }
    if config.source == "pnlink" or config.pn:
        input_dict["pnlink"] = _to_plain(config.pn)

    def _outputs_for(proc_name: str) -> list[dict[str, Any]]:
        return [
            _to_plain(out)
            for out in config.outputs
            if isinstance(out, Mapping) and out.get("processor") == proc_name
        ]

    def _attach_outputs(entry: dict[str, Any], outs: list[dict[str, Any]]) -> None:
        if len(outs) == 1:
            entry["output"] = outs[0]
        else:
            entry["outputs"] = outs

    channels_dict: dict[str, Any] = {}
    body_names = body_processor_names(config.processors)
    if body_names:
        proc_name = body_names[0]
        opts = _to_plain(config.processor_options.get(proc_name) or {})
        retargeter = resolve_retargeter(proc_name, opts)
        ch_meta = config.channels.get("body") or {}
        exec_val: Any = str(ch_meta.get("execution", "inproc"))
        if retargeter == "pn_mink" and isinstance(opts.get("pn_mink"), dict):
            sub = opts["pn_mink"]
            mode = str(sub.get("execution", exec_val))
            extra = {
                k: sub[k]
                for k in ("python", "timeout_ms", "startup_timeout_ms")
                if k in sub
            }
            exec_val = {"mode": mode, **extra} if extra else mode
        retarget_dict = {k: v for k, v in opts.items() if k != "retargeter"}
        entry: dict[str, Any] = {
            "enabled": True,
            "retargeter": retargeter,
            "processor": proc_name,
            "execution": exec_val,
            "retarget": retarget_dict,
        }
        _attach_outputs(entry, _outputs_for(proc_name))
        channels_dict["body"] = entry

    for ch_name, proc_name in (
        ("left_hand", "rp_hand_left"),
        ("right_hand", "rp_hand_right"),
    ):
        if proc_name in config.processors:
            opts = _to_plain(config.processor_options.get(proc_name) or {})
            ch_meta = config.channels.get(ch_name) or {}
            retargeter = str(opts.get("retargeter", "controller")).strip().lower()
            exec_mode = str(
                opts.get("execution", ch_meta.get("execution", "inproc"))
            ).strip().lower()
            extra = {
                k: opts[k]
                for k in ("python", "timeout_ms", "startup_timeout_ms")
                if k in opts
            }
            exec_val = {"mode": exec_mode, **extra} if extra else exec_mode
            retarget_dict = {
                k: v
                for k, v in opts.items()
                if k not in {"retargeter", "execution", "python", "timeout_ms", "startup_timeout_ms"}
            }
            entry = {
                "enabled": True,
                "retargeter": retargeter,
                "processor": proc_name,
                "execution": exec_val,
                "retarget": retarget_dict,
            }
            _attach_outputs(entry, _outputs_for(proc_name))
            channels_dict[ch_name] = entry

    for ch_name, ch_meta in (config.channels or {}).items():
        if ch_name not in channels_dict:
            channels_dict[ch_name] = {
                "enabled": bool(ch_meta.get("enabled", False)),
                "retargeter": str(ch_meta.get("retargeter", "none")),
                "processor": None,
                "execution": str(ch_meta.get("execution", "inproc")),
                "retarget": _to_plain(ch_meta.get("options") or {}),
                "outputs": [],
            }

    sup = config.supervision or {}
    runtime_dict: dict[str, Any] = {
        "publish_mode": str(sup.get("publish_mode", "fixed_rate")),
        "output_rate_hz": float(sup.get("output_rate_hz", config.rate_hz)),
        "startup_timeout_ms": float(config.startup_timeout_ms),
        "freshness_timeout_ms": float(config.freshness_timeout_ms),
        "delayed_after_ms": float(
            sup.get("delayed_after_ms", float(config.freshness_timeout_ms) / 2.0)
        ),
        "stale_after_ms": float(
            sup.get("stale_after_ms", float(config.freshness_timeout_ms))
        ),
        "hand_stale_after_ms": float(
            sup.get("hand_stale_after_ms", _HAND_STALE_AFTER_MS[config.source])
        ),
        "stale_action": str(sup.get("stale_action", "stop")),
        "rate_window_s": float(sup.get("rate_window_s", 1.0)),
        "controller_stop": bool(
            sup["controller_stop"]
            if "controller_stop" in sup
            else (config.source != "pnlink")
        ),
    }

    deploy_dict = _to_plain(config.deploy or {})
    if deploy_dict.get("enabled") and isinstance(
        deploy_dict.get("publish_joint_offsets"), list
    ):
        offsets_list = deploy_dict["publish_joint_offsets"]
        joint_names, _ = resolve_rp1_layout(joint_count=len(offsets_list))
        deploy_dict["publish_joint_offsets"] = {
            name: float(val)
            for name, val in zip(joint_names, offsets_list)
            if float(val) != 0.0
        }

    return {
        "input": input_dict,
        "channels": channels_dict,
        "runtime": runtime_dict,
        "visualization": _to_plain(config.visualization or {}),
        "pico_topics": _to_plain(config.pico_topics or {}),
        "deploy": deploy_dict,
        "control": _to_plain(config.control or {}),
    }


_RECORDING_MIGRATION = (
    "recording moved to robodata: teleop no longer starts or stops recordings. "
    "Remove the recording block (or set recording.enabled: false) and bind "
    "start/stop in robodata; PICO button edges are available on the control "
    "API event stream (control.enabled: true)."
)


def _accept_legacy_recording_block(raw: Any) -> None:
    """Silently accept a disabled legacy ``recording:`` block, reject an enabled one."""

    if raw is None:
        return
    if not isinstance(raw, Mapping):
        raise TeleopValidationError("recording must be a mapping. " + _RECORDING_MIGRATION)
    enabled = raw.get("enabled", False)
    if type(enabled) is not bool:
        raise TeleopValidationError("recording.enabled must be true or false")
    if enabled:
        raise TeleopValidationError(_RECORDING_MIGRATION)


CONTROL_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "command_endpoint": "tcp://127.0.0.1:5590",
    "status_endpoint": "tcp://127.0.0.1:5591",
    "status_rate_hz": 10.0,
    "publish_on_start": False,
    # 0 disables the control lease (P3 behaviour: E stays as last set).
    "lease_timeout_ms": 0.0,
}
_MIN_LEASE_TIMEOUT_MS = 100.0
_CONTROL_ENDPOINT_SCHEMES = ("tcp://", "ipc://", "inproc://")


def validate_control_options(
    raw: Any,
    *,
    supervision_enabled: bool,
    outputs: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Validate the optional top-level ``control:`` block (local ZMQ control API)."""

    if raw is not None and not isinstance(raw, Mapping):
        raise TeleopValidationError("control must be a mapping")
    values = dict(raw or {})
    unknown = set(values) - set(CONTROL_DEFAULTS)
    if unknown:
        raise TeleopValidationError(f"unsupported control options: {sorted(unknown)}")
    merged = {**CONTROL_DEFAULTS, **values}
    for key in ("enabled", "publish_on_start"):
        if type(merged[key]) is not bool:
            raise TeleopValidationError(f"control.{key} must be a boolean")
    for key in ("command_endpoint", "status_endpoint"):
        endpoint = merged[key]
        if not isinstance(endpoint, str) or not endpoint.startswith(_CONTROL_ENDPOINT_SCHEMES):
            raise TeleopValidationError(
                f"control.{key} must be a tcp://, ipc:// or inproc:// endpoint"
            )
    if merged["command_endpoint"] == merged["status_endpoint"]:
        raise TeleopValidationError("control.command_endpoint and status_endpoint must differ")
    rate = merged["status_rate_hz"]
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate <= 0:
        raise TeleopValidationError("control.status_rate_hz must be finite and positive")
    merged["status_rate_hz"] = float(rate)
    lease = merged["lease_timeout_ms"]
    if (
        isinstance(lease, bool)
        or not isinstance(lease, (int, float))
        or not math.isfinite(lease)
        or lease < 0
    ):
        raise TeleopValidationError("control.lease_timeout_ms must be a finite number >= 0")
    if 0 < lease < _MIN_LEASE_TIMEOUT_MS:
        raise TeleopValidationError(
            f"control.lease_timeout_ms must be 0 (disabled) or >= {_MIN_LEASE_TIMEOUT_MS:g}"
        )
    merged["lease_timeout_ms"] = float(lease)
    if lease > 0 and merged["publish_on_start"]:
        raise TeleopValidationError(
            "control.publish_on_start cannot be true with a control lease: "
            "publish permission E may only be granted by the lease holder"
        )
    if merged["enabled"]:
        if not supervision_enabled:
            raise TeleopValidationError(
                "control.enabled requires supervised outputs "
                "(the control API drives the supervised output worker)"
            )
        if any(
            isinstance(output, Mapping) and output.get("type") == "ros2_ufo_latent"
            for output in outputs
        ):
            raise TeleopValidationError(
                "control.enabled is not supported with ros2_ufo_latent outputs"
            )
    return merged


def load_config(path: str | Path, *, sparse5: bool = False, sparse5_view: bool = False) -> TeleopConfig:
    """Load a YAML mapping and validate it as :class:`TeleopConfig`."""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise RuntimeError("PyYAML is required to load teleop YAML configuration") from exc
    source = Path(path)
    with source.open("r", encoding="utf-8") as stream:
        data: Any = yaml.safe_load(stream)
    if data is None:
        data = {}
    if not isinstance(data, Mapping):
        raise TeleopValidationError("teleop config root must be a mapping")
    data = expand_config_value(data)
    data = dict(data)
    retired, unsafe = _retire_old_keys(data)
    legacy_supervision = data.get("supervision")
    if legacy_supervision is not None and not isinstance(legacy_supervision, Mapping):
        raise TeleopValidationError(
            "top-level supervision must be a mapping of limits; it cannot be switched off"
        )
    values = dict(data)
    if "recording" in values:
        _accept_legacy_recording_block(values.pop("recording"))

    has_runtime = "runtime" in data
    is_option_b_channels = _is_option_b_channels(data)
    is_option_b = has_runtime or ("channels" in data)

    if has_runtime and ("safety" in data or "supervision" in data):
        raise TeleopValidationError(
            "use either runtime or legacy safety/supervision, not both"
        )
    if is_option_b_channels and ("processing" in data or "outputs" in data):
        raise TeleopValidationError(
            "use either Option B channels (with retarget/output) or legacy processing/outputs, not both"
        )

    has_explicit_capture = False
    has_explicit_components = "components" in values
    has_legacy_component_blocks = ("input_fields" in values) or ("body_input" in values)

    source_config = values.pop("input", None)
    if source_config is not None:
        if not isinstance(source_config, Mapping):
            raise TeleopValidationError("input must be a mapping")
        unknown_input = set(source_config) - {
            "source",
            "mode",
            "rate_hz",
            "components",
            "capture",
            "pn",
            "pnlink",
            *COMPONENT_FIELDS,
        }
        if unknown_input:
            raise TeleopValidationError(
                f"unsupported input options: {sorted(unknown_input)}"
            )
        values["source"] = source_config.get("source", values.get("source", "pico"))
        values["source_mode"] = source_config.get("mode", values.get("source_mode", "polling"))
        values["rate_hz"] = source_config.get("rate_hz", values.get("rate_hz", 50.0))
        if "pn" in source_config and "pnlink" in source_config:
            raise TeleopValidationError(
                "configure either input.pnlink or legacy input.pn, not both"
            )
        if "pnlink" in source_config:
            values["pn"] = source_config.get("pnlink")
        elif "pn" in source_config:
            values["pn"] = source_config.get("pn")

        configured_fields = {
            component: source_config[component]
            for component in COMPONENT_FIELDS
            if component in source_config
        }
        if "capture" in source_config:
            if configured_fields or "input_fields" in values:
                raise TeleopValidationError(
                    "configure either input.capture or legacy input component blocks, not both"
                )
            has_explicit_capture = True
            active_components, parsed_fields = _parse_input_capture(source_config["capture"])
            if "components" in source_config:
                has_explicit_components = True
                explicit_components = tuple(source_config["components"])
                if set(explicit_components) != set(active_components):
                    raise TeleopValidationError(
                        "input.components does not match active components in input.capture: "
                        f"{list(explicit_components)} != {list(active_components)}"
                    )
                values["components"] = explicit_components
            else:
                values["components"] = active_components
            values["input_fields"] = parsed_fields
        else:
            if "components" in source_config:
                has_explicit_components = True
                values["components"] = tuple(source_config["components"])
            elif not is_option_b and not has_explicit_components:
                values["components"] = ("head", "controllers", "hands", "body")
            if configured_fields:
                has_legacy_component_blocks = True
                if "input_fields" in values:
                    raise TeleopValidationError(
                        "configure input fields either under input or with "
                        "top-level input_fields, not both"
                    )
                # Membership is significant: an absent block preserves legacy
                # all-getter behavior, while an explicit null block selects the
                # component's conservative defaults.
                values["input_fields"] = configured_fields

    values["source"] = normalize_source(values.get("source", "pico"))

    if has_runtime:
        _lower_runtime_block(
            values.pop("runtime"),
            source=values["source"],
            values=values,
        )
    else:
        safety = values.pop("safety", None)
        if safety:
            values["freshness_timeout_ms"] = safety.get(
                "freshness_timeout_ms", values.get("freshness_timeout_ms", 200.0)
            )
            values["startup_timeout_ms"] = safety.get(
                "startup_timeout_ms", values.get("startup_timeout_ms", 5000.0)
            )
        if "supervision" in values:
            values["supervision"] = dict(values["supervision"] or {})

    if is_option_b_channels:
        raw_channels = values.pop("channels")
        (
            compiled_processors,
            compiled_processor_options,
            compiled_outputs,
            compiled_channels,
        ) = _compile_option_b_channels(
            raw_channels,
            default_timeout_ms=float(values.get("freshness_timeout_ms", 200.0)),
            explicit_retarget=values.get("retarget"),
        )
        values["processors"] = compiled_processors
        values["processor_options"] = compiled_processor_options
        values["outputs"] = compiled_outputs
        if "retarget" not in values or values["retarget"] is None:
            values["retarget"] = bool(body_processor_names(compiled_processors))
        values["channels"] = compiled_channels
    else:
        processing = values.pop("processing", None)
        if processing:
            values["processors"] = tuple(
                processing.get("processors", values.get("processors", ()))
            )
            values["processor_options"] = processing.get(
                "options", values.get("processor_options", {})
            )
            if "retarget" in processing:
                values["retarget"] = processing.get("retarget")
        if "outputs" in values:
            values["outputs"] = tuple(values["outputs"] or ())

    if unsafe and values.get("outputs"):
        raise TeleopValidationError(
            f"{', '.join(unsafe)} cannot be used with outputs: the Supervisor "
            "always decides about start and stop. Remove the setting."
        )
    if "pico_topics" in values:
        values["pico_topics"] = dict(values["pico_topics"] or {})
    if "deploy" in values:
        values["deploy"] = dict(values["deploy"] or {})
    if "control" in values:
        if values["control"] is not None and not isinstance(values["control"], Mapping):
            raise TeleopValidationError("control must be a mapping")
        values["control"] = dict(values["control"] or {})
    if sparse5:
        deploy = values.get("deploy", {})
        reference_outputs = [
            output for output in values.get("outputs", ())
            if isinstance(output, Mapping) and output.get("type") == "ros2_float_array"
            and output.get("processor") in RP1_BODY_PROCESSORS
        ]
        if not deploy.get("enabled") or len(reference_outputs) != 1:
            raise TeleopValidationError("sparse5 requires a 28-DoF RP1 deploy profile with one ROS 2 reference output")
        output = {**reference_outputs[0], "sparse5_topic": "/tracking/sparse5_reference"}
        if sparse5_view:
            output["sparse5_view"] = True
        if hand_processor_names(values.get("processors", ())):
            print(f"{source}: --sparse5 sends only the body; hand outputs are off", file=sys.stderr)
        values["outputs"] = (output,)
        values["visualization"] = {"enabled": False}
        values["pico_topics"] = {"enabled": False}
        processor = output["processor"]
        options = dict(values.get("processor_options") or {})
        options[processor] = {**(options.get(processor) or {}), "build_fk_reference": False}
        values["processor_options"] = options

    if (
        is_option_b
        and not has_explicit_capture
        and not has_explicit_components
        and not has_legacy_component_blocks
    ):
        eff_processors = values.get("processors", DEFAULT_PROCESSORS)
        eff_processor_options = values.get("processor_options") or {}
        eff_retarget = (
            bool(body_processor_names(eff_processors))
            if values.get("retarget") is None
            else bool(values["retarget"])
        )
        derived_components, derived_fields = _auto_derive_capture(
            processors=eff_processors,
            processor_options=eff_processor_options,
            has_outputs=bool(values.get("outputs")),
            visualization=values.get("visualization"),
            pico_topics=values.get("pico_topics"),
            deploy=values.get("deploy"),
            control=values.get("control"),
            source=values["source"],
            retarget=eff_retarget,
        )
        values["components"] = derived_components
        values["input_fields"] = derived_fields

    config = TeleopConfig(**values)
    if retired:
        limit = config.supervision.get("stale_after_ms")
        effect = "" if limit is None else f" (output now stops after {limit:g} ms without data)"
        print(
            f"{source}: ignored settings that the Supervisor replaced: "
            + "; ".join(retired) + effect,
            file=sys.stderr,
        )
    return config
