"""Validated live settings. Preview configuration stays device-independent."""

from dataclasses import dataclass, field
from pathlib import Path
import math

from .config import PreviewConfig, _document, _resource
from .contracts.frames import CHANNELS, PN_COMMANDS
from .contracts.targets import finite_tuple
from .recording.config import recording_settings


def positive(value, name, maximum=1e6):
    result = float(value)
    if not math.isfinite(result) or not 0 < result <= maximum:
        raise ValueError(f"{name} must be positive and <= {maximum}")
    return result


def integer(value, name, maximum=65536):
    number = positive(value, name, maximum)
    if number != int(number) or isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    return int(number)


def controller_settings(document):
    allowed = {"open", "grasp", "pinch", "scale", "deadzone"}
    if set(document) - (allowed | {"left", "right"}):
        raise ValueError("Unknown controller setting")
    common = {k: v for k, v in document.items() if k in allowed}
    result = {}
    for side in ("left", "right"):
        overrides = document.get(side, {})
        if not isinstance(overrides, dict) or set(overrides) - allowed:
            raise ValueError(f"Invalid {side} controller overrides")
        values = {**common, **overrides}
        for key in ("open", "grasp", "pinch"):
            values[key] = finite_tuple(values[key], 6, f"{side}.{key}")
            if any(not 0 <= v <= 1 for v in values[key]):
                raise ValueError("Controller presets must be in [0, 1]")
        values["scale"] = positive(values.get("scale", 1), f"{side}.scale", 1)
        values["deadzone"] = float(values.get("deadzone", 0.05))
        if not 0 <= values["deadzone"] < 0.5:
            raise ValueError("Controller deadzone must be in [0, 0.5)")
        result[side] = values
    return result


@dataclass(frozen=True)
class LiveConfig:
    preview: PreviewConfig
    source_kind: str
    source_mode: str
    source_hz: float
    timeout_ns: dict[str, int]
    transition_ns: dict[str, int]
    startup_timeout_s: float
    body: dict
    controller: dict
    hand_mode: str
    hand_dexpilot_config: Path
    buttons: dict[str, str]
    ros_enabled: bool
    ros_topics: dict[str, str]
    output_hz: float
    control_hz: float
    tick_hz: float
    lease_ns: int
    event_capacity: int
    worker_poll_s: float
    shutdown_timeout_s: float
    terminate_timeout_s: float
    control_debug: bool
    stand_preserve_xy_yaw: bool
    follow_align_xy_yaw: bool
    performance_log: bool = False
    performance_log_dir: Path = Path("logs/performance")
    initial_e: bool = False
    pn: dict = field(default_factory=dict)
    dj06: dict = field(default_factory=lambda: {
        "enabled": False,
        "address": "",
        "mapping": {},
        "buttons": {},
    })
    recording: dict = field(default_factory=lambda: recording_settings({}))

    @classmethod
    def load(cls, path):
        path = Path(path).expanduser().resolve()
        doc = _document(path)
        preview = PreviewConfig.load(path)
        from .outputs.ros2 import RP1_JOINT_NAMES
        if set(preview.stand.joint_names) != set(RP1_JOINT_NAMES):
            raise ValueError("Live sources require the RP1 28-DoF robot configuration")
        source = doc.get("source", {})
        source_kind = str(source.get("kind", "pico")).strip().lower()
        if source_kind not in ("pico", "pn", "pnlink"):
            raise ValueError("source.kind must be pico, pn or pnlink")
        mode = source.get("mode", "callback")
        if mode not in ("polling", "callback"):
            raise ValueError("source.mode must be polling or callback")
        if source_kind in ("pn", "pnlink") and mode != "polling":
            raise ValueError("PN-Link source requires source.mode: polling")
        runtime = doc.get("runtime", {})
        timeouts = {c: int(positive(runtime.get("timeout_ms", {}).get(c, 200 if c == "body" else 250),
                                    f"{c} timeout") * 1e6) for c in CHANNELS}
        transitions = {}
        for c in CHANNELS:
            value = float(runtime.get("transition_ms", {}).get(c, 2000 if c == "body" else 300))
            if not math.isfinite(value) or value < 0:
                raise ValueError("transition_ms must be finite and nonnegative")
            transitions[c] = int(value * 1e6)
        body_path = _resource(path, doc["body"])
        body = _document(body_path)
        body["robot_xml"] = _resource(body_path, body["robot_xml"])
        if source_kind in ("pn", "pnlink"):
            body["solve_hz"] = positive(body.get("solve_hz", 50), "PN solve_hz", 50)
            if body["solve_hz"] < 10:
                raise ValueError("PN solve_hz must be between 10 and 50")
            body["root_z_offset_m"] = float(body.get("root_z_offset_m", -0.04))
            if not math.isfinite(body["root_z_offset_m"]):
                raise ValueError("PN root_z_offset_m must be finite")
            body["calibration"] = _resource(body_path, body["calibration"])
        else:
            body["ik_config"] = _resource(body_path, body["ik_config"])
            body["actual_human_height"] = positive(body.get("actual_human_height", 1.75), "human height", 3)
            if body.get("height_strategy", "bootstrap") not in ("none", "bootstrap", "per_frame"):
                raise ValueError("Invalid height_strategy")
            if not math.isfinite(float(body.get("min_link_height_m", 0))):
                raise ValueError("Invalid min_link_height_m")
            body["height_bootstrap_frames"] = integer(body.get("height_bootstrap_frames", 30), "height_bootstrap_frames")
            if not isinstance(body.get("align_pelvis_xy_yaw", True), bool):
                raise ValueError("align_pelvis_xy_yaw must be boolean")
        pn = doc.get("pn", {})
        if source_kind in ("pn", "pnlink"):
            if not isinstance(pn, dict):
                raise ValueError("pn must be a mapping")
            auto_start_capture = pn.get("auto_start_capture", True)
            if not isinstance(auto_start_capture, bool):
                raise ValueError("pn.auto_start_capture must be boolean")
            calibration_delay_s = float(pn.get("calibration_delay_s", 10))
            if not math.isfinite(calibration_delay_s) or not 0 <= calibration_delay_s <= 120:
                raise ValueError("pn.calibration_delay_s must be between 0 and 120")
            provider = pn.get("provider", {})
            if not isinstance(provider, dict) or provider.get("kind", "sdk") not in ("sdk", "jsonl", "factory"):
                raise ValueError("pn.provider.kind must be sdk, jsonl or factory")
            if provider.get("kind") == "jsonl":
                if not provider.get("path"):
                    raise ValueError("pn.provider.path is required for jsonl")
                provider = {**provider, "path": str(_resource(path, provider["path"]))}
            if provider.get("kind") == "factory" and ":" not in str(provider.get("factory", "")):
                raise ValueError("pn.provider.factory must be module:callable")
            pn = {**pn, "provider": provider,
                  "calibration_delay_s": calibration_delay_s, "auto_start_capture": auto_start_capture}
        controller = controller_settings(_document(_resource(path, doc["controller"])))
        hand_mode = str(doc.get("hand_mode", "controller")).strip().lower()
        if hand_mode not in ("controller", "skeleton"):
            raise ValueError("hand_mode must be controller or skeleton")
        # Resolve this optional resource after scalar validation below. This
        # keeps malformed runtime settings useful when a config is copied to a
        # temporary directory without its adjacent solver resource.
        dexpilot_value = doc.get("dexpilot")
        buttons = dict(source.get("buttons", {"right_primary": "A", "left_primary": "X"}))
        if any(k not in ("left_primary", "right_primary", "left_secondary", "right_secondary", "left_axis_click", "right_axis_click")
               or v not in ("A", "X", "E", "STOP", "RECORD_START", "RECORD_STOP") for k, v in buttons.items()):
            raise ValueError("Invalid PICO button mapping")
        dj06_doc = doc.get("dj06", {})
        if isinstance(dj06_doc, str):
            dj06_doc = _document(_resource(path, dj06_doc))
        if not isinstance(dj06_doc, dict):
            raise ValueError("dj06 must be a mapping")
        dj06 = {
            "enabled": dj06_doc.get("enabled", False),
            "address": dj06_doc.get("address", ""),
            "mapping": dj06_doc.get("mapping", {}),
            "buttons": dj06_doc.get("buttons", {}),
            "swipe_invert_x": dj06_doc.get("swipe_invert_x", False),
            "swipe_invert_y": dj06_doc.get("swipe_invert_y", False),
        }
        if not isinstance(dj06["enabled"], bool) or not isinstance(dj06["address"], str):
            raise ValueError("dj06.enabled and dj06.address are invalid")
        allowed_directions = {"UP", "DOWN", "LEFT", "RIGHT"}
        allowed_actions = {"A", "X", "E", "STOP", "C", "RECORD_START", "RECORD_STOP"}
        if source_kind in ("pn", "pnlink"):
            allowed_actions |= PN_COMMANDS
        if (not isinstance(dj06["mapping"], dict)
                or set(dj06["mapping"]) - allowed_directions
                or any(action not in allowed_actions for action in dj06["mapping"].values())):
            raise ValueError("Invalid dj06 mapping")
        if (not isinstance(dj06["buttons"], dict)
                or any(type(code) is not int or not 0 < code <= 0x2ff for code in dj06["buttons"])
                or any(action not in allowed_actions for action in dj06["buttons"].values())):
            raise ValueError("Invalid dj06 buttons")
        if any(not isinstance(dj06[key], bool) for key in ("swipe_invert_x", "swipe_invert_y")):
            raise ValueError("dj06 swipe inversion settings must be boolean")
        ros = doc.get("ros", {})
        if not isinstance(ros.get("enabled", True), bool):
            raise ValueError("ros.enabled must be boolean")
        topics = {"body": "/tracking/current_reference", "left": "/dexhand_left/cmd", "right": "/dexhand_right/cmd"}
        topics.update(ros.get("topics", {}))
        if set(topics) != set(CHANNELS) or any(not isinstance(v, str) or not v.startswith("/") for v in topics.values()):
            raise ValueError("Invalid ROS topics")
        debug = doc.get("logging", {}).get("control_debug", False)
        performance_log = doc.get("logging", {}).get("performance", False)
        if not isinstance(performance_log, bool):
            raise ValueError("logging.performance must be boolean")
        performance_dir = (path.parent / doc.get("logging", {}).get(
            "performance_dir", "../../logs/performance")).resolve()
        if not isinstance(debug, bool):
            raise ValueError("logging.control_debug must be boolean")
        tick_hz = positive(runtime.get("tick_hz", 50), "tick_hz", 500)
        lease_ns = int(positive(runtime.get("output_lease_ms", 100), "output_lease_ms", 1000) * 1e6)
        if lease_ns <= 1e9 / tick_hz:
            raise ValueError("output_lease_ms must exceed one runtime tick")
        spatial = {key: runtime.get(key, True) for key in ("stand_preserve_xy_yaw", "follow_align_xy_yaw")}
        if any(not isinstance(value, bool) for value in spatial.values()):
            raise ValueError("XY/yaw policy settings must be boolean")
        # Evaluate every scalar setting before resolving the optional solver
        # file so callers see the actual malformed setting first.
        source_hz = positive(source.get("rate_hz", 50), "source rate", 500)
        startup_timeout = positive(runtime.get("startup_timeout_s", 60), "startup timeout")
        output_hz = positive(ros.get("rate_hz", 50), "output rate", 200)
        if ros.get("enabled", True) and tick_hz != output_hz:
            raise ValueError("runtime.tick_hz must equal ros.rate_hz: control and publication share one clock")
        control_hz = positive(source.get("control_hz", 100), "control_hz", 1000)
        event_capacity = integer(runtime.get("event_queue_capacity", 256), "event_queue_capacity")
        worker_poll_s = positive(runtime.get("worker_poll_ms", 2), "worker_poll_ms", 1000) / 1000
        shutdown_timeout = positive(runtime.get("shutdown_timeout_s", 2), "shutdown_timeout_s", 60)
        terminate_timeout = positive(runtime.get("terminate_timeout_s", 1), "terminate_timeout_s", 60)
        default_dexpilot_path = Path(__file__).resolve().parents[2] / "configs/hands/rp_hand_dexpilot.yaml"
        if hand_mode != "skeleton":
            # Controller mode never imports or validates the solver resource.
            dexpilot_path = default_dexpilot_path
        elif dexpilot_value is None:
            dexpilot_path = default_dexpilot_path
        else:
            if not isinstance(dexpilot_value, str) or not dexpilot_value.strip():
                raise ValueError("dexpilot must be a non-empty resource path")
            dexpilot_path = _resource(path, dexpilot_value)
        if hand_mode == "skeleton":
            solver_document = _document(dexpilot_path)
            profile_value = solver_document.get("hand_model_profile")
            if profile_value is not None and (not isinstance(profile_value, str) or not profile_value.strip()):
                raise ValueError("hand_model_profile must be a resource path")
            solver_profile = _resource(dexpilot_path, profile_value) if profile_value is not None else None
            if solver_profile != preview.hand_model_profile:
                raise ValueError("DexPilot and preview must use the same hand_model_profile")
        recording_doc = doc.get("recording", {})
        if isinstance(recording_doc, str):
            recording_doc = _document(_resource(path, recording_doc))
        recording = recording_settings(recording_doc)
        return cls(preview, source_kind, mode, source_hz,
                   timeouts, transitions, startup_timeout,
                   body, controller, hand_mode, dexpilot_path, buttons, ros.get("enabled", True), topics,
                   output_hz, control_hz, tick_hz, lease_ns, event_capacity, worker_poll_s,
                   shutdown_timeout, terminate_timeout, debug,
                   spatial["stand_preserve_xy_yaw"], spatial["follow_align_xy_yaw"], performance_log, performance_dir,
                   False, pn, dj06, recording=recording)
