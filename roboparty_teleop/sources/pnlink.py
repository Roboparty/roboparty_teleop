"""Perception Neuron (PN-Link / Axis) polling source, UDP preflight, and FK.

For live ``provider="sdk"`` runs, ``mocap_api.py`` and the optional
``mocap_main_base.py`` are loaded lazily from an explicit ``sdk_dir``, the
``PN_RP1_SDK_DIR`` environment variable, or the bundled ``vendor/pnlink`` copy,
in that order. Offline ``provider="jsonl"`` replay never loads the SDK.
"""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
import errno
import importlib.util
import ipaddress
import json
import math
import os
from pathlib import Path
import socket
import sys
import threading
import time
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from ..acquisition import AcquisitionPlan
from ..contract import TeleopValidationError
from ..paths import DEFAULT_PN_RP1_SDK_DIR
from .base import Source, SourceFrame


class PNLinkNetworkError(TeleopValidationError):
    """Raised when PN-Link UDP endpoint validation or bind preflight fails."""


class PNLinkSDKError(RuntimeError):
    """Raised when the PN SDK cannot be located or loaded."""


PN_PARENTS: Mapping[str, str | None] = {
    "Hips": None,
    "RightUpLeg": "Hips",
    "RightLeg": "RightUpLeg",
    "RightFoot": "RightLeg",
    "LeftUpLeg": "Hips",
    "LeftLeg": "LeftUpLeg",
    "LeftFoot": "LeftLeg",
    "Spine": "Hips",
    "Spine1": "Spine",
    "Spine2": "Spine1",
    "Neck": "Spine2",
    "Neck1": "Neck",
    "Head": "Neck1",
    "RightShoulder": "Spine2",
    "RightArm": "RightShoulder",
    "RightForeArm": "RightArm",
    "RightHand": "RightForeArm",
    "LeftShoulder": "Spine2",
    "LeftArm": "LeftShoulder",
    "LeftForeArm": "LeftArm",
    "LeftHand": "LeftForeArm",
}
PN_BODY_JOINT_NAMES: tuple[str, ...] = tuple(PN_PARENTS)

# PN native axes (+X left, +Y up, +Z forward) -> canonical (+X fwd, +Y left, +Z up).
NATIVE_TO_CANONICAL = np.array(
    [[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
    dtype=np.float64,
)
NATIVE_TO_CANONICAL.setflags(write=False)

PN_KEY_COMMANDS: Mapping[str, str] = {
    "n": "CommandStartCapture",
    "c": "CommandCalibrateMotion",
    "f": "CommandStopCapture",
    "r": "CommandResumeOriginalHandsPosture",
    "0": "CommandClearZeroMotionDrift",
    "o": "CommandResumeOriginalPosture",
    "z": "CommandZeroPosition",
}
_GENERATION_BUMP_KEYS = frozenset({"c", "0", "o", "z"})
PN_OPERATOR_KEYS = ("n", "f", "c", "r")
# Poses received while these run are transitional and must not reach the robot.
_POSE_BLOCKING_KEYS = frozenset({"f", "c", "r"})
_COMMAND_TIMEOUT_S = 120.0
_SDK_MODULE_NAMES = ("mocap_api", "mocap_main_base")
_REQUIRED_SDK_MODULES = ("mocap_api",)


@dataclass(frozen=True, slots=True)
class PNLinkNetworkConfig:
    """UDP endpoints for a PN-Link receiver and server."""

    local_ip: str = "10.42.0.101"
    local_port: int = 8002
    server_ip: str = "10.42.0.202"
    server_port: int = 8080


@dataclass(frozen=True, slots=True)
class PNJointRecord:
    """One local joint transform in a PN skeleton hierarchy."""

    name: str
    position: tuple[float, float, float]
    quaternion_wxyz: tuple[float, float, float, float]
    parent: str | None = None


def validate_pn_network(config: PNLinkNetworkConfig) -> PNLinkNetworkConfig:
    """Validate unicast IPv4 endpoints, port ranges, and distinct local/server IPs."""

    endpoints: dict[str, Any] = {}
    for role in ("local", "server"):
        raw_ip = getattr(config, f"{role}_ip")
        if not isinstance(raw_ip, str):
            raise PNLinkNetworkError(f"PN {role} IP must be an IPv4 address: {raw_ip!r}")
        try:
            address = ipaddress.IPv4Address(raw_ip)
        except (ipaddress.AddressValueError, TypeError) as exc:
            raise PNLinkNetworkError(
                f"PN {role} IP must be an IPv4 address: {raw_ip!r}"
            ) from exc
        if (
            address.is_unspecified
            or address.is_multicast
            or int(address) == 0xFFFFFFFF
        ):
            raise PNLinkNetworkError(
                f"PN {role} IP must be a concrete unicast IPv4 address: {raw_ip!r}"
            )
        port = getattr(config, f"{role}_port")
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise PNLinkNetworkError(
                f"PN {role} port must be between 1 and 65535: {port!r}"
            )
        endpoints[f"{role}_ip"] = str(address)
        endpoints[f"{role}_port"] = port
    if endpoints["local_ip"] == endpoints["server_ip"]:
        raise PNLinkNetworkError(
            "PN local IP and PN-Link server IP must differ; local IP belongs to this PC"
        )
    return PNLinkNetworkConfig(**endpoints)


def preflight_pn_network(config: PNLinkNetworkConfig) -> PNLinkNetworkConfig:
    """Validate endpoints and probe a local UDP bind before entering the native SDK."""

    validated = validate_pn_network(config)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((validated.local_ip, validated.local_port))
    except OSError as exc:
        endpoint = f"{validated.local_ip}:{validated.local_port}"
        if exc.errno == errno.EADDRNOTAVAIL:
            detail = (
                f"this PC does not own {validated.local_ip}; configure its actual "
                "PN-facing IPv4 address"
            )
        elif exc.errno == errno.EADDRINUSE:
            detail = "the UDP port is already in use"
        else:
            detail = str(exc)
        raise PNLinkNetworkError(
            f"PN UDP cannot bind local {endpoint}: {detail}. "
            f"PN-Link target is {validated.server_ip}:{validated.server_port}."
        ) from exc
    return validated


def _normalize_quaternion(quaternion: Any, name: str) -> np.ndarray:
    q = np.asarray(quaternion, dtype=np.float64).reshape(-1)
    if q.shape != (4,) or not np.all(np.isfinite(q)):
        raise ValueError(f"PN joint {name!r} quaternion must contain 4 finite wxyz values")
    norm = float(np.linalg.norm(q))
    if norm < 1e-8:
        raise ValueError(f"PN joint {name!r} has a zero-norm quaternion")
    return q / norm


def _quat_multiply(lhs: np.ndarray, rhs: np.ndarray) -> np.ndarray:
    aw, ax, ay, az = lhs
    bw, bx, by, bz = rhs
    return np.array(
        [
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        ],
        dtype=np.float64,
    )


def _rotate_vector(quaternion: np.ndarray, vector: np.ndarray) -> np.ndarray:
    cross = 2.0 * np.cross(quaternion[1:], vector)
    return vector + quaternion[0] * cross + np.cross(quaternion[1:], cross)


def _coerce_joint_records(
    joints: Mapping[str, Any] | Sequence[PNJointRecord | Mapping[str, Any]],
) -> dict[str, PNJointRecord]:
    records: dict[str, PNJointRecord] = {}
    if isinstance(joints, Mapping):
        items = joints.items()
        for key, value in items:
            if isinstance(value, PNJointRecord):
                record = value
            elif isinstance(value, Mapping):
                record = PNJointRecord(
                    name=str(value.get("name", key)),
                    position=tuple(float(v) for v in value["position"]),
                    quaternion_wxyz=tuple(float(v) for v in value["quaternion_wxyz"]),
                    parent=(
                        None
                        if value.get("parent") is None
                        else str(value["parent"])
                    ),
                )
            else:
                raise TypeError(f"unsupported PN joint entry for {key!r}: {type(value).__name__}")
            records[record.name] = record
        return records

    for item in joints:
        if isinstance(item, PNJointRecord):
            record = item
        elif isinstance(item, Mapping):
            record = PNJointRecord(
                name=str(item["name"]),
                position=tuple(float(v) for v in item["position"]),
                quaternion_wxyz=tuple(float(v) for v in item["quaternion_wxyz"]),
                parent=None if item.get("parent") is None else str(item["parent"]),
            )
        else:
            raise TypeError(f"unsupported PN joint record: {type(item).__name__}")
        records[record.name] = record
    return records


def pn_local_to_world_fk(
    joints: Mapping[str, Any] | Sequence[PNJointRecord | Mapping[str, Any]],
    *,
    position_scale: float = 0.01,
    native_axes: bool = True,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Convert local PN joint records to canonical world poses via parent-child FK.

    When ``native_axes`` is true, local coordinates in PN native axes (+X left,
    +Y up, +Z forward) are conjugated to canonical ROS axes (+X forward, +Y left,
    +Z up) using ``NATIVE_TO_CANONICAL`` (``z, x, y``) and scaled by
    ``position_scale`` (default ``0.01`` for cm -> m). Local ``wxyz`` quaternions
    are conjugated via ``q[[0, 3, 1, 2]]``.
    """

    scale = float(position_scale)
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError("position_scale must be positive and finite")

    records = _coerce_joint_records(joints)
    local_poses: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for name, record in records.items():
        pos = np.asarray(record.position, dtype=np.float64).reshape(-1)
        if pos.shape != (3,) or not np.all(np.isfinite(pos)):
            raise ValueError(f"PN joint {name!r} position must contain 3 finite values")
        quat = _normalize_quaternion(record.quaternion_wxyz, name)
        if native_axes:
            pos_out = (NATIVE_TO_CANONICAL @ pos) * scale
            quat_out = quat[[0, 3, 1, 2]].copy()
        else:
            pos_out = pos * scale
            quat_out = quat
        local_poses[name] = (pos_out, quat_out)

    world: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    visiting: set[str] = set()

    def resolve(name: str) -> tuple[np.ndarray, np.ndarray]:
        if name in world:
            return world[name]
        if name in visiting:
            raise ValueError(f"cycle detected in PN skeleton hierarchy at {name!r}")
        visiting.add(name)
        record = records[name]
        local_pos, local_quat = local_poses[name]
        parent_name = record.parent
        if parent_name is None:
            result = (local_pos.copy(), local_quat.copy())
        else:
            if parent_name not in records:
                raise ValueError(
                    f"PN joint {name!r} references missing parent {parent_name!r}"
                )
            parent_pos, parent_quat = resolve(parent_name)
            world_pos = parent_pos + _rotate_vector(parent_quat, local_pos)
            world_quat = _normalize_quaternion(
                _quat_multiply(parent_quat, local_quat), name
            )
            result = (world_pos, world_quat)
        visiting.remove(name)
        world[name] = result
        return result

    for joint_name in records:
        resolve(joint_name)
    return world


def _resolve_sdk_dir(sdk_dir: str | Path | None) -> Path:
    configured = sdk_dir if sdk_dir not in (None, "") else os.environ.get("PN_RP1_SDK_DIR")
    configured = configured or DEFAULT_PN_RP1_SDK_DIR
    directory = Path(configured).expanduser().resolve()
    missing = [
        name + ".py"
        for name in _REQUIRED_SDK_MODULES
        if not (directory / (name + ".py")).is_file()
    ]
    if missing:
        raise PNLinkSDKError(
            f"PN SDK directory {directory} is missing required vendor file(s): "
            f"{', '.join(missing)}"
        )
    return directory


def _import_sdk_module(name: str, directory: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, directory / f"{name}.py")
    if spec is None or spec.loader is None:
        raise PNLinkSDKError(f"cannot load PN SDK module {name} from {directory}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_pn_sdk(sdk_dir: str | Path | None = None) -> tuple[Any, Any]:
    """Lazily import ``(mocap_api, mocap_main_base_or_none)`` from the resolved SDK directory."""

    directory = _resolve_sdk_dir(sdk_dir)
    previous = {name: sys.modules.get(name) for name in _SDK_MODULE_NAMES}
    original_path = sys.path[:]
    try:
        sys.path.insert(0, str(directory))
        api = _import_sdk_module("mocap_api", directory)
        base_module: Any = None
        if (directory / "mocap_main_base.py").is_file():
            with suppress(Exception):
                base_module = _import_sdk_module("mocap_main_base", directory)
    except Exception as exc:
        for name, old in previous.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
        raise PNLinkSDKError(
            f"failed to import PN SDK from {directory}: {exc}"
        ) from exc
    finally:
        sys.path[:] = original_path
    return api, base_module


def _extract_avatar_joints(api: Any, avatar_handle: Any) -> list[PNJointRecord]:
    """Traverse an SDK avatar joint tree into local PNJointRecord entries."""

    avatar = api.MCPAvatar(avatar_handle)
    records: list[PNJointRecord] = []

    def visit(joint: Any, parent_name: str | None) -> None:
        name = str(joint.get_name())
        pos = joint.get_local_position()
        if pos is None and hasattr(joint, "get_default_local_position"):
            pos = joint.get_default_local_position()
        if pos is None:
            return
        # mocap_api.MCPJoint.get_local_rotation() returns (w, x, y, z).
        rot = joint.get_local_rotation()
        rot_tuple = tuple(float(v) for v in rot)
        pos_tuple = tuple(float(v) for v in pos)
        records.append(
            PNJointRecord(
                name=name,
                position=(pos_tuple[0], pos_tuple[1], pos_tuple[2]),
                quaternion_wxyz=(rot_tuple[0], rot_tuple[1], rot_tuple[2], rot_tuple[3]),
                parent=parent_name,
            )
        )
        for child in joint.get_children():
            visit(child, name)

    root = avatar.get_root_joint()
    if root is not None:
        visit(root, None)
    return records


def _extract_pn_hand_joints(
    records: Sequence[PNJointRecord],
    side: str,
) -> dict[str, dict[str, Any]]:
    """Extract local PN-native hand joints for ``side`` with wrist rooted at ``parent=None``."""
    prefix = side.capitalize()
    root_name = prefix + "Hand"
    hand_prefix = root_name
    inhand_prefix = prefix + "InHand"
    joints: dict[str, dict[str, Any]] = {}
    for rec in records:
        if not (rec.name.startswith(hand_prefix) or rec.name.startswith(inhand_prefix)):
            continue
        joints[rec.name] = {
            "parent": None if rec.name == root_name else rec.parent,
            "position": list(rec.position),
            "wxyz": list(rec.quaternion_wxyz),
        }
    return joints


def _is_finger_joint(name: str) -> bool:
    return name not in PN_PARENTS and name.startswith(
        ("LeftHand", "RightHand", "LeftInHand", "RightInHand")
    )


_HAND_STATE_KEYS = ("active", "is_active", "generation")


def _checked_hand(state: Mapping[str, Any], timestamp_ns: int) -> dict[str, Any]:
    """Return one hand sample stamped with its arrival, or raise if it is unusable."""

    joints = state.get("pn_joints")
    if joints is None:
        joints = {
            name: joint
            for name, joint in state.items()
            if name not in _HAND_STATE_KEYS and name != "timestamp_ns"
        }
    if not joints:
        raise ValueError("no joints")
    for name, joint in joints.items():
        position = np.asarray(joint["position"], dtype=np.float64)
        if position.shape != (3,) or not np.all(np.isfinite(position)):
            raise ValueError(f"PN joint {name!r} position must contain 3 finite values")
        _normalize_quaternion(joint.get("wxyz", joint.get("quaternion_wxyz")), name)
    return {
        **{key: state[key] for key in _HAND_STATE_KEYS if key in state},
        "pn_joints": joints,
        "timestamp_ns": timestamp_ns,
    }


class PNLinkPollingSource(Source):
    """Pull-based Perception Neuron source supporting live SDK or JSONL replay."""

    def __init__(
        self,
        network: PNLinkNetworkConfig | Mapping[str, Any] | None = None,
        *,
        sdk_dir: str | Path | None = None,
        rate_hz: float = 100.0,
        acquisition_plan: AcquisitionPlan | None = None,
        provider: str = "sdk",
        replay_path: str | Path | None = None,
        loop_replay: bool = False,
        position_scale: float = 0.01,
        native_axes: bool = True,
        auto_start_capture: bool = True,
        calibration_delay_s: float = 10.0,
    ) -> None:
        if isinstance(network, Mapping):
            self.network = PNLinkNetworkConfig(**dict(network))
        elif network is None:
            self.network = PNLinkNetworkConfig()
        else:
            self.network = network

        self.rate_hz = float(rate_hz)
        if not math.isfinite(self.rate_hz) or self.rate_hz <= 0.0:
            raise TeleopValidationError("PNLinkPollingSource rate_hz must be positive")
        self.sdk_dir = None if sdk_dir in (None, "") else Path(sdk_dir).expanduser()
        self.provider = str(provider).strip().lower()
        if self.provider not in {"sdk", "jsonl"}:
            raise TeleopValidationError(
                f"PNLinkPollingSource provider must be 'sdk' or 'jsonl', got {provider!r}"
            )
        self.replay_path = (
            None if replay_path in (None, "") else Path(replay_path).expanduser()
        )
        self.loop_replay = bool(loop_replay)
        self.position_scale = float(position_scale)
        self.native_axes = bool(native_axes)
        self.acquisition_plan = (
            acquisition_plan
            if acquisition_plan is not None
            else AcquisitionPlan.from_input(("body",))
        )

        self._generation = 0
        self._started = False
        self._api: Any = None
        self._app: Any = None
        self._replay_records: list[dict[str, Any]] = []
        self._replay_index = 0
        self._command_history: list[str] = []
        self.auto_start_capture = bool(auto_start_capture)
        self.calibration_delay_s = float(calibration_delay_s)
        self._bad_sample_s: dict[str, float] = {}
        self._command_lock = threading.RLock()
        self._reset_commands()

    def _reset_commands(self) -> None:
        with self._command_lock:
            self._capturing = False
            self._stopped = False
            self._pending: str | None = None
            self._pending_sent = False
            self._pending_ready: Callable[[], bool] | None = None
            self._command_activity_s = 0.0
            self._calibration_at: float | None = None
            self._calibration_activity_s = 0.0
            self._last_progress = ""

    @property
    def generation(self) -> int:
        """Monotonic counter incremented on start/reconnect and calibration resets."""

        return self._generation

    @property
    def command_history(self) -> tuple[str, ...]:
        """Sequence of dispatched PN command keys (for diagnostics/tests)."""

        return tuple(self._command_history)

    def _body_enabled(self) -> bool:
        return "body" in self.acquisition_plan.components and self.acquisition_plan.enabled(
            "body", "pose"
        )

    def _hands_enabled(self) -> bool:
        return "hands" in self.acquisition_plan.components and self.acquisition_plan.enabled(
            "hands", "pose"
        )

    def start(self) -> None:
        """Open the configured PN provider (UDP preflight + SDK or JSONL file)."""

        if self._started:
            self.close()
        if self.provider == "jsonl":
            if self.replay_path is None or not self.replay_path.is_file():
                raise FileNotFoundError(
                    f"PN jsonl replay file not found: {self.replay_path}"
                )
            records: list[dict[str, Any]] = []
            with self.replay_path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    text = line.strip()
                    if not text:
                        continue
                    parsed = json.loads(text)
                    if not isinstance(parsed, dict):
                        raise ValueError("PN jsonl replay lines must be JSON objects")
                    records.append(parsed)
            self._replay_records = records
            self._replay_index = 0
            self._started = True
            self._generation += 1
            return

        # Live SDK path: always run UDP preflight BEFORE loading/opening native SDK.
        validated = preflight_pn_network(self.network)
        self.network = validated
        api, _base = load_pn_sdk(self.sdk_dir)
        app = api.MCPApplication()
        try:
            settings = api.MCPSettings()
            settings.set_bvh_data(api.MCPBvhData.Binary)
            settings.set_bvh_transformation(api.MCPBvhDisplacement.Enable)
            settings.set_bvh_rotation(api.MCPBvhRotation.YXZ)
            settings.SetSettingsUDPEx(validated.local_ip, validated.local_port)
            settings.SetSettingsUDPServer(validated.server_ip, validated.server_port)
            app.set_settings(settings)
            opened, error = app.open()
            if not opened:
                raise PNLinkNetworkError(
                    f"PN SDK open failed: {error}; local="
                    f"{validated.local_ip}:{validated.local_port}, target="
                    f"{validated.server_ip}:{validated.server_port}"
                )
        except Exception:
            with suppress(Exception):
                app.close()
            raise
        self._api = api
        self._app = app
        self._reset_commands()
        self._started = True
        self._generation += 1
        if self.auto_start_capture:
            self.request_command("n")

    def send_command(self, key: str) -> bool:
        """Dispatch a PN command key (N/C/F/R/0/O/Z). Returns True if recognized."""

        normalized = str(key).strip().lower()
        command_name = PN_KEY_COMMANDS.get(normalized)
        if command_name is None:
            return False
        self._command_history.append(normalized)
        if normalized in _GENERATION_BUMP_KEYS:
            self._generation += 1
        if self.provider == "sdk" and self._app is not None and self._api is not None:
            command_enum = getattr(self._api.EMCPCommand, command_name)
            queue_fn = getattr(self._app, "queue_command", None) or getattr(
                self._app, "queue_server_command", None
            )
            if callable(queue_fn):
                queue_fn(command_enum)
        return True

    def dispatch_key(self, key: str) -> bool:
        """Alias for :meth:`send_command` matching PN CLI key conventions."""

        return self.send_command(key)

    @property
    def follow_allowed(self) -> bool:
        """False while capture is stopped or a PN command is withholding poses."""

        if self.provider != "sdk":
            return True
        # No lock: the robot output thread asks this, and _command_lock is held
        # while progress is printed, which a stalled terminal can block forever.
        # Read _pending first: a finished command updates _capturing before it.
        pending = self._pending
        return self._capturing and pending not in _POSE_BLOCKING_KEYS

    @property
    def calibration_activity_s(self) -> float:
        """Monotonic time of the latest calibration progress, or 0.0 if none."""

        with self._command_lock:
            return self._calibration_activity_s

    def request_command(self, key: str, *, ready: Callable[[], bool] | None = None) -> bool:
        """Queue an operator command (N/F/C/R) from any thread.

        ``poll()`` sends it, so every SDK call stays on the polling thread.
        Calibration first waits for ``ready()``, then for ``calibration_delay_s``.
        """

        normalized = str(key).strip().lower()
        if normalized not in PN_OPERATOR_KEYS or self.provider != "sdk" or not self._started:
            return False
        with self._command_lock:
            if self._pending is not None:
                print(f"PN-Link: command {self._pending.upper()} is still running", flush=True)
                return False
            if normalized in {"c", "r"} and not self._capturing:
                print("PN-Link: press N and wait for capture before C or R", flush=True)
                return False
            self._pending = normalized
            if normalized == "n":
                self._stopped = False
            self._pending_sent = False
            self._pending_ready = ready if normalized == "c" else None
            self._calibration_at = None
            self._last_progress = ""
        return True

    def _finish_command(self) -> None:
        self._pending = None
        self._pending_sent = False
        self._pending_ready = None
        self._calibration_at = None

    def _report_progress(self, text: str) -> None:
        if text != self._last_progress:
            self._last_progress = text
            print(f"PN-Link: {text}", flush=True)

    def _advance_command(self) -> None:
        with self._command_lock:
            key = self._pending
            if key is None:
                return
            now = time.monotonic()
            if self._pending_sent:
                if now - self._command_activity_s > _COMMAND_TIMEOUT_S:
                    print(
                        f"PN-Link: command {key.upper()} got no reply for "
                        f"{_COMMAND_TIMEOUT_S:.0f}s; giving up",
                        flush=True,
                    )
                    self._finish_command()
                return
            if key == "c":
                self._calibration_activity_s = now
                if self._calibration_at is None:
                    if self._pending_ready is not None and not self._pending_ready():
                        self._report_progress("returning to stand before calibration")
                        return
                    self._calibration_at = now + self.calibration_delay_s
                remaining = math.ceil(max(0.0, self._calibration_at - now))
                if remaining > 0:
                    self._report_progress(f"calibration starts in {remaining}s")
                    return
            try:
                self.send_command(key)
            except RuntimeError as exc:
                print(f"PN-Link: command {key.upper()} failed: {exc}", flush=True)
                self._finish_command()
                return
            self._pending_sent = True
            self._command_activity_s = now
            print(f"PN-Link: command {key.upper()} sent", flush=True)

    def _calibration_progress(self, command: Any, handle: Any) -> str:
        try:
            progress = self._api.MCPCalibrateMotionProgress(command.get_progress(handle))
            step, name = progress.get_step_current_pose()
            steps = self._api.MCPCalibrateMotionProgressStep
            if step == steps.CalibrateMotionProgressStep_Countdown:
                value, name = progress.get_countdown_current_pose()
                return f"{name}: countdown {value}"
            if step == steps.CalibrateMotionProgressStep_Progress:
                value, name = progress.get_progress_current_pose()
                return f"{name}: {value}%"
            return f"{name}: preparing"
        except RuntimeError as exc:
            # The device can drop progress metadata while it changes poses.
            return f"calibration progress unavailable: {exc}"

    def _handle_reply(self, response: Any) -> bool:
        """Process one SDK reply. Return True when it completes the pending command."""

        with self._command_lock:
            command = self._api.MCPCommand()
            handle = response._commandHandle
            key = self._pending if self._pending_sent else None
            if response._replay != self._api.MCPReplay.MCPReplay_Result:
                if key is not None:
                    self._command_activity_s = time.monotonic()
                if key == "c":
                    self._calibration_activity_s = self._command_activity_s
                    if response._replay == self._api.MCPReplay.MCPReplay_Running:
                        self._report_progress(self._calibration_progress(command, handle))
                return False
            try:
                code = command.get_result_code(handle)
                detail = "" if code == 0 else command.get_result_message(handle)
            except (RuntimeError, TypeError) as exc:
                code, detail = None, str(exc)
            with suppress(RuntimeError):
                command.destroy_command(handle)
            if key is None:
                return False
            # The SDK reports an already satisfied start/stop as an error.
            lowered = str(detail).lower()
            succeeded = (
                code == 0
                or (key == "n" and "capture is running" in lowered)
                or (key == "f" and "capture is stopped" in lowered)
            )
            if key == "c":
                self._calibration_activity_s = time.monotonic()
            if succeeded:
                if key in {"n", "f"}:
                    self._capturing = key == "n"
                    self._stopped = key == "f"
                print(
                    {
                        "n": "PN-Link: capture started",
                        "f": "PN-Link: capture stopped; press N to resume",
                        "c": "PN-Link: calibration complete; press A to follow",
                        "r": "PN-Link: hand posture restored; press A to follow",
                    }[key],
                    flush=True,
                )
            else:
                print(
                    f"PN-Link: command {key.upper()} failed: {detail} (code={code})",
                    flush=True,
                )
            self._finish_command()
            return True

    def _build_frame(
        self,
        *,
        timestamp_ns: int,
        world_body: dict[str, tuple[np.ndarray, np.ndarray]] | None,
        hands_payload: Mapping[str, Any] | None,
    ) -> SourceFrame:
        received_mono = time.monotonic_ns()
        received_wall = time.time_ns()
        component_timestamps: dict[str, int] = {}

        body_out = None
        body_ts = 0
        if self._body_enabled() and world_body is not None:
            body_out = {
                name: (
                    np.asarray(pose[0], dtype=np.float64),
                    np.asarray(pose[1], dtype=np.float64),
                )
                for name, pose in world_body.items()
            }
            body_ts = timestamp_ns
            component_timestamps["body"] = timestamp_ns

        hands_out: dict[str, Any] = {}
        if self._hands_enabled() and isinstance(hands_payload, Mapping) and hands_payload:
            for side, state in hands_payload.items():
                try:
                    hands_out[side] = _checked_hand(state, timestamp_ns)
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    self._report_bad_sample(f"{side} hand", exc)
            if hands_out:
                component_timestamps["hands"] = timestamp_ns

        return SourceFrame(
            timestamp_ns=timestamp_ns,
            body=body_out,
            hands=hands_out,
            component_timestamps=component_timestamps,
            body_timestamp_ns=body_ts,
            received_monotonic_ns=received_mono,
            received_wall_time_ns=received_wall,
        )

    def _report_bad_sample(self, channel: str, error: Exception) -> None:
        now = time.monotonic()
        if now - self._bad_sample_s.get(channel, -math.inf) >= 1.0:
            self._bad_sample_s[channel] = now
            detail = f"missing {error}" if isinstance(error, KeyError) else str(error)
            print(f"PN-Link: dropped an invalid {channel} sample: {detail}", flush=True)

    def _world_or_none(
        self,
        joints: Any,
        *,
        position_scale: float | None = None,
        native_axes: bool | None = None,
    ) -> dict[str, tuple[np.ndarray, np.ndarray]] | None:
        """World poses, or ``None`` if this one sample is unusable."""

        try:
            return pn_local_to_world_fk(
                joints,
                position_scale=self.position_scale if position_scale is None else position_scale,
                native_axes=self.native_axes if native_axes is None else native_axes,
            )
        except (KeyError, TypeError, ValueError) as exc:
            self._report_bad_sample("body", exc)
            return None

    def _poll_jsonl(self) -> SourceFrame | None:
        if not self._replay_records:
            return None
        if self._replay_index >= len(self._replay_records):
            if self.loop_replay:
                self._replay_index = 0
            else:
                return None
        record = self._replay_records[self._replay_index]
        self._replay_index += 1

        if "timestamp_ns" in record:
            timestamp_ns = int(record["timestamp_ns"])
        elif "source_time_s" in record:
            timestamp_ns = int(round(float(record["source_time_s"]) * 1e9))
        else:
            timestamp_ns = int(round((self._replay_index / self.rate_hz) * 1e9))

        world_body: dict[str, tuple[np.ndarray, np.ndarray]] | None = None
        if self._body_enabled():
            if "local_joints" in record:
                world_body = self._world_or_none(
                    record["local_joints"],
                    position_scale=float(record.get("position_scale", self.position_scale)),
                    native_axes=bool(record.get("native_axes", self.native_axes)),
                )
            elif "joints" in record:
                world_body = self._world_or_none(
                    record["joints"],
                    position_scale=float(record.get("position_scale", self.position_scale)),
                    native_axes=bool(record.get("native_axes", self.native_axes)),
                )
            elif "world_poses" in record or "poses" in record:
                raw_poses = record.get("world_poses", record.get("poses"))
                if isinstance(raw_poses, Mapping):
                    world_body = {
                        str(name): (
                            np.asarray(pose[0], dtype=np.float64),
                            np.asarray(pose[1], dtype=np.float64),
                        )
                        for name, pose in raw_poses.items()
                    }

        hands_payload = record.get("hands") if isinstance(record.get("hands"), Mapping) else None
        return self._build_frame(
            timestamp_ns=timestamp_ns,
            world_body=world_body,
            hands_payload=hands_payload,
        )

    def _poll_sdk(self) -> SourceFrame | None:
        if self._app is None or self._api is None:
            return None
        self._advance_command()
        latest_avatar = None
        for event in self._app.poll_next_event():
            if event.event_type == self._api.MCPEventType.AvatarUpdated:
                latest_avatar = event.event_data.avatar_handle
            elif event.event_type == self._api.MCPEventType.CommandReply:
                if self._handle_reply(event.event_data.commandRespond):
                    latest_avatar = None
        if latest_avatar is None:
            return None
        with self._command_lock:
            # Packets still in flight after F must not count as resumed capture.
            if self._stopped or self._pending in _POSE_BLOCKING_KEYS:
                return None
            # A device left capturing by another client streams without a reply.
            self._capturing = True

        world_body: dict[str, tuple[np.ndarray, np.ndarray]] | None = None
        hands_payload: dict[str, Any] = {}
        if self._body_enabled() or self._hands_enabled():
            joint_records = _extract_avatar_joints(self._api, latest_avatar)
            if self._body_enabled():
                all_world = self._world_or_none(
                    [record for record in joint_records if not _is_finger_joint(record.name)]
                )
                if all_world is not None and set(PN_BODY_JOINT_NAMES).issubset(all_world):
                    world_body = {name: all_world[name] for name in PN_BODY_JOINT_NAMES}
            if self._hands_enabled():
                for side in ("left", "right"):
                    hand_joints = _extract_pn_hand_joints(joint_records, side)
                    if hand_joints:
                        hands_payload[side] = hand_joints

        if world_body is None and not hands_payload:
            return None

        timestamp_ns = time.monotonic_ns()
        return self._build_frame(
            timestamp_ns=timestamp_ns,
            world_body=world_body,
            hands_payload=hands_payload or None,
        )

    def poll(self) -> SourceFrame | None:
        """Return the latest available PN frame, or ``None`` if none is ready."""

        if not self._started:
            raise RuntimeError("PNLinkPollingSource must be started before poll()")
        if self.provider == "jsonl":
            return self._poll_jsonl()
        return self._poll_sdk()

    def close(self) -> None:
        """Close the PN SDK session or clear replay state."""

        self._started = False
        self._reset_commands()
        app = self._app
        self._app = None
        self._api = None
        if app is not None:
            with suppress(Exception):
                app.close()
        self._replay_records = []
        self._replay_index = 0
