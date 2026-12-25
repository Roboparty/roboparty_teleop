"""PN-Link / Axis to RP1.3.2 mink differential-IK body retargeter.

Builds MuJoCo ``MjModel``, ``mink.Configuration``, ``mink.FrameTask``, posture
regularizers, and motion/floor/collision limits directly from the PN calibration
JSON and RP1 MJCF without requiring GMR or Cython.

Supports three execution modes via :mod:`roboparty_teleop.runtime.lanes`:
- ``"inproc"``: zero-copy in-process solve.
- ``"spawn"``: isolated ``multiprocessing`` spawn worker over binary pipe IPC.
- ``"external_python"``: separate Python venv worker over binary stdio IPC.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any, Mapping
import xml.etree.ElementTree as ET

import numpy as np
from scipy.spatial.transform import Rotation

from ..paths import DEFAULT_PN_CALIBRATION, DEFAULT_RP1_28DOF_ROBOT_XML
from ..runtime.lanes import (
    ExecutionLane,
    ExecutionMode,
    ExternalPythonLane,
    SpawnLane,
)
from ..sources.pnlink import PN_BODY_JOINT_NAMES
from .body_retarget import scale_from_table

ROBOT_JOINT_NAMES: tuple[str, ...] = (
    "left_hip_pitch_joint",
    "left_hip_roll_joint",
    "left_hip_yaw_joint",
    "left_knee_joint",
    "left_ankle_pitch_joint",
    "left_ankle_roll_joint",
    "right_hip_pitch_joint",
    "right_hip_roll_joint",
    "right_hip_yaw_joint",
    "right_knee_joint",
    "right_ankle_pitch_joint",
    "right_ankle_roll_joint",
    "waist_roll_joint",
    "waist_yaw_joint",
    "left_shoulder_pitch_joint",
    "left_shoulder_roll_joint",
    "left_shoulder_yaw_joint",
    "left_elbow_joint",
    "left_wrist_roll_joint",
    "left_wrist_yaw_joint",
    "left_wrist_pitch_joint",
    "right_shoulder_pitch_joint",
    "right_shoulder_roll_joint",
    "right_shoulder_yaw_joint",
    "right_elbow_joint",
    "right_wrist_roll_joint",
    "right_wrist_yaw_joint",
    "right_wrist_pitch_joint",
)

IDLE_QPOS = np.array(
    [
        0.0, 0.0, 0.78, 1.0, 0.0, 0.0, 0.0,
        -0.1, 0.0, 0.0, -0.3, -0.2, 0.0,
        0.1, 0.0, 0.0, 0.3, -0.2, 0.0,
        0.0, 0.0,
        0.2, 0.2, 0.0, -1.2, 0.0, 0.0, 0.0,
        -0.2, -0.2, 0.0, 1.2, 0.0, 0.0, 0.0,
    ],
    dtype=np.float64,
)

DEFAULT_OUTPUT_LIMITS: dict[str, Any] = {
    "joint_velocity_rad_s": [4.0] * 28,
    "joint_acceleration_rad_s2": [40.0] * 28,
    "root_linear_velocity_limit_m_s": 1.5,
    "root_linear_acceleration_limit_m_s2": 8.0,
    "root_angular_velocity_limit_rad_s": 3.0,
    "root_angular_acceleration_limit_rad_s2": 20.0,
}

DEFAULT_SOLVER: dict[str, Any] = {
    "backend": "daqp",
    "damping": 0.01,
    "posture_cost": 0.01,
    "knee_posture_cost": 3.0,
    "stance_root_position_cost": 8.0,
    "task_gain": 0.7,
    "floor_enabled": True,
    "floor_clearance_m": 0.002,
    "floor_approach_gain": 0.25,
    "floor_braking_acceleration_m_s2": 3.0,
    "floor_braking_margin_m": 0.003,
    "collision_enabled": False,
    "reference_task_tracking": False,
}

DEFAULT_CONTACT: dict[str, Any] = {
    "enabled": True,
    "enter_height_m": 0.035,
    "exit_height_m": 0.075,
    "enter_speed_m_s": 0.20,
    "exit_speed_m_s": 0.60,
    "anchor_release_distance_m": 0.065,
    "enter_frames": 3,
    "exit_frames": 2,
    "source_floor_height_m": 0.0,
    "position_cost": 300.0,
    "orientation_cost": 30.0,
}

DEFAULT_TORSO_COMPENSATION: dict[str, Any] = {
    "enabled": True,
    "pitch_limit_deg": 50.0,
}

_PICO_TO_PN_JOINT_MAP: Mapping[str, str] = {
    "Hips": "Pelvis",
    "RightUpLeg": "Right_Hip",
    "RightLeg": "Right_Knee",
    "RightFoot": "Right_Ankle",
    "LeftUpLeg": "Left_Hip",
    "LeftLeg": "Left_Knee",
    "LeftFoot": "Left_Ankle",
    "Spine": "Spine1",
    "Spine1": "Spine2",
    "Spine2": "Spine3",
    "Neck": "Neck",
    "Neck1": "Neck",
    "Head": "Head",
    "RightShoulder": "Right_Collar",
    "RightArm": "Right_Shoulder",
    "RightForeArm": "Right_Elbow",
    "RightHand": "Right_Wrist",
    "LeftShoulder": "Left_Collar",
    "LeftArm": "Left_Shoulder",
    "LeftForeArm": "Left_Elbow",
    "LeftHand": "Left_Wrist",
}

_WORKER_SCRIPT = Path(__file__).resolve().parents[1] / "runtime" / "pn_mink_worker.py"
_WORKER_FACTORY_PATH = "roboparty_teleop.runtime.pn_mink_worker:create_pn_mink_handler"


def _normalize_quaternion(quaternion: Any) -> np.ndarray:
    q = np.asarray(quaternion, dtype=np.float64).reshape(-1)
    if q.shape != (4,) or not np.all(np.isfinite(q)):
        raise ValueError("quaternion must contain four finite wxyz values")
    norm = float(np.linalg.norm(q))
    if norm < 1e-8:
        raise ValueError("zero quaternion is not a valid PN pose")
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


def _rotate_vector(quaternion: np.ndarray, vector: Any) -> np.ndarray:
    q = np.asarray(quaternion, dtype=np.float64)
    v = np.asarray(vector, dtype=np.float64)
    cross = 2.0 * np.cross(q[1:], v)
    return v + q[0] * cross + np.cross(q[1:], cross)


def _rotation(q_wxyz: Any) -> Rotation:
    q = np.asarray(q_wxyz, dtype=np.float64)
    return Rotation.from_quat(q[[1, 2, 3, 0]])


def _wxyz(rotation: Rotation) -> np.ndarray:
    return rotation.as_quat()[[3, 0, 1, 2]]


def _joint_acceleration_enabled(limits: Mapping[str, Any]) -> bool:
    enabled = limits.get("joint_acceleration_enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("joint_acceleration_enabled must be boolean")
    return enabled


def _validated_qpos(qpos: Any, lower: np.ndarray, upper: np.ndarray) -> np.ndarray:
    q = np.asarray(qpos, dtype=np.float64).copy()
    if q.shape != (35,) or not np.all(np.isfinite(q)):
        raise ValueError("RP1 reference must contain 35 finite values")
    norm = float(np.linalg.norm(q[3:7]))
    if norm < 1e-8:
        raise ValueError("RP1 root quaternion cannot be zero")
    q[3:7] /= norm
    if np.any(q[7:] < lower - 1e-8) or np.any(q[7:] > upper + 1e-8):
        raise ValueError("RP1 initial reference is outside model joint limits")
    return q


def _validate_position(position: Any, name: str) -> np.ndarray:
    pos = np.asarray(position, dtype=np.float64).reshape(-1)
    if pos.shape != (3,) or not np.all(np.isfinite(pos)):
        raise ValueError(f"PN {name} position must contain 3 finite values")
    return pos


def normalize_pn_pose_dict(poses: Mapping[str, Any]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Accept either a 21-joint PN pose dict or a 24-joint PICO/XRobot pose dict."""

    if "Hips" in poses:
        return {
            str(name): (
                _validate_position(pose[0], str(name)),
                _normalize_quaternion(pose[1]),
            )
            for name, pose in poses.items()
        }
    if "Pelvis" in poses:
        mapped: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for pn_name, pico_name in _PICO_TO_PN_JOINT_MAP.items():
            if pico_name not in poses:
                raise ValueError(f"body pose dict is missing required joint {pico_name!r}")
            pose = poses[pico_name]
            mapped[pn_name] = (
                _validate_position(pose[0], pico_name),
                _normalize_quaternion(pose[1]),
            )
        return mapped
    raise ValueError("poses must contain PN ('Hips') or canonical PICO ('Pelvis') body joints")


def pack_pn_poses(poses: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Pack a PN (or PICO) pose mapping into contiguous (21, 3) and (21, 4) arrays."""

    normalized = normalize_pn_pose_dict(poses)
    positions = np.empty((len(PN_BODY_JOINT_NAMES), 3), dtype=np.float64)
    quaternions = np.empty((len(PN_BODY_JOINT_NAMES), 4), dtype=np.float64)
    for idx, name in enumerate(PN_BODY_JOINT_NAMES):
        if name not in normalized:
            raise ValueError(f"PN frame misses body joint {name!r}")
        positions[idx] = normalized[name][0]
        quaternions[idx] = normalized[name][1]
    return positions, quaternions


def unpack_pn_poses(
    positions: np.ndarray, quaternions_wxyz: np.ndarray
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Unpack (21, 3) and (21, 4) arrays back into a PN pose mapping."""

    pos = np.asarray(positions, dtype=np.float64)
    quat = np.asarray(quaternions_wxyz, dtype=np.float64)
    if pos.shape != (len(PN_BODY_JOINT_NAMES), 3) or quat.shape != (len(PN_BODY_JOINT_NAMES), 4):
        raise ValueError(
            f"expected PN pose arrays of shape ({len(PN_BODY_JOINT_NAMES)}, 3/4), "
            f"got {pos.shape} and {quat.shape}"
        )
    return {
        name: (pos[idx], quat[idx])
        for idx, name in enumerate(PN_BODY_JOINT_NAMES)
    }


def pn_knee_flexion(poses: Mapping[str, Any]) -> dict[str, float]:
    """Unsigned anatomical knee flexion from PN thigh/shin world vectors."""

    result: dict[str, float] = {}
    for side in ("Left", "Right"):
        hip, knee, ankle = (
            np.asarray(poses[side + joint][0], dtype=np.float64)
            for joint in ("UpLeg", "Leg", "Foot")
        )
        thigh, shin = knee - hip, ankle - knee
        if (
            not np.isfinite(thigh).all()
            or not np.isfinite(shin).all()
            or float(np.linalg.norm(thigh)) < 0.005
            or float(np.linalg.norm(shin)) < 0.005
        ):
            raise ValueError(
                f"PN {side} knee flexion requires finite noncollapsed leg segments"
            )
        result[side.lower()] = math.atan2(
            float(np.linalg.norm(np.cross(thigh, shin))),
            float(np.dot(thigh, shin)),
        )
    return result


class PNSourceAdapter:
    """Map canonical PN 21-joint world poses to RP1.3.2 target body frames."""

    def __init__(self, config: Mapping[str, Any] | str | Path) -> None:
        if isinstance(config, (str, Path)):
            config = json.loads(Path(config).expanduser().resolve().read_text(encoding="utf-8"))
        self.calibration = config["source_calibration"]
        self.required_joints = tuple(self.calibration["required_joints"])
        self.rules = tuple(self.calibration["position_rules"])
        self.frames = dict(self.calibration["target_frames"])
        self.root_scale = float(self.calibration["root_position_scale"])
        self.source_root_ref = np.asarray(
            self.calibration["source_root_reference_position_m"], dtype=np.float64
        )
        self.robot_root_ref = np.asarray(
            self.calibration["root_reference_position_m"], dtype=np.float64
        )
        self.torso_compensation = {
            **DEFAULT_TORSO_COMPENSATION,
            **config.get("torso_compensation", {}),
        }
        if not isinstance(self.torso_compensation["enabled"], bool):
            raise ValueError("torso compensation enabled must be a boolean")
        limit = float(self.torso_compensation["pitch_limit_deg"])
        if not math.isfinite(limit) or not 0.0 < limit < 90.0:
            raise ValueError("torso compensation pitch limit must be between 0 and 90 degrees")
        self.torso_pitch_limit = math.radians(limit)

        hip_pivots = [
            np.asarray(rule["reference_delta_m"], dtype=np.float64)
            for rule in self.rules
            if rule["name"] in ("left_hip_pivot", "right_hip_pivot")
        ]
        if len(hip_pivots) != 2:
            raise ValueError("PN calibration needs both mechanical hip pivots")
        self.hip_pivot_local = np.mean(hip_pivots, axis=0)

    def torso_compensation_angle(self, poses: Mapping[str, Any]) -> float:
        hips = _normalize_quaternion(poses["Hips"][1])
        torso = _normalize_quaternion(poses["Spine2"][1])
        inverse_hips = hips * np.array([1.0, -1.0, -1.0, -1.0])
        torso_axis = _rotate_vector(
            _quat_multiply(inverse_hips, torso), np.array([0.0, 0.0, 1.0])
        )
        pitch = math.atan2(float(torso_axis[0]), float(torso_axis[2]))
        if not self.torso_compensation["enabled"]:
            return 0.0
        return float(np.clip(pitch, -self.torso_pitch_limit, self.torso_pitch_limit))

    def target_frames(self, poses: Mapping[str, Any]) -> dict[str, list[np.ndarray]]:
        missing = set(self.required_joints) - set(poses)
        if missing:
            raise ValueError(f"PN frame misses body joints: {sorted(missing)}")
        positions: dict[str, np.ndarray] = {}
        rotations: dict[str, np.ndarray] = {}
        for name in self.required_joints:
            pose = poses[name]
            if len(pose) != 2:
                raise ValueError(f"PN {name} pose must be [xyz_m, quaternion_wxyz]")
            position = np.asarray(pose[0], dtype=np.float64)
            if position.shape != (3,) or not np.all(np.isfinite(position)):
                raise ValueError(f"PN {name} has an invalid world position")
            positions[name] = position
            rotations[name] = _normalize_quaternion(pose[1])

        pitch = self.torso_compensation_angle(poses)
        hips_rotation = rotations["Hips"]
        virtual_rotation = _normalize_quaternion(
            _quat_multiply(
                hips_rotation,
                np.array([math.cos(pitch / 2.0), 0.0, math.sin(pitch / 2.0), 0.0]),
            )
        )
        root_correction = _rotate_vector(hips_rotation, self.hip_pivot_local) - _rotate_vector(
            virtual_rotation, self.hip_pivot_local
        )
        rotations["Hips"] = virtual_rotation

        mapped: dict[str, np.ndarray] = {}
        for rule in self.rules:
            name, kind = rule["name"], rule["kind"]
            if kind == "root":
                mapped[name] = (
                    self.robot_root_ref
                    + self.root_scale * (positions["Hips"] - self.source_root_ref)
                    + root_correction
                )
            elif kind == "offset":
                mapped[name] = mapped[rule["anchor"]] + _rotate_vector(
                    rotations[rule["driver"]], rule["reference_delta_m"]
                )
            elif kind == "segment":
                delta = positions[rule["source_child"]] - positions[rule["source_parent"]]
                length = float(np.linalg.norm(delta))
                if length < 0.005:
                    raise ValueError(
                        f"PN segment {rule['source_parent']} -> {rule['source_child']} is collapsed"
                    )
                mapped[name] = (
                    mapped[rule["anchor"]]
                    + float(rule["target_length_m"]) * delta / length
                    + _rotate_vector(rotations[rule["driver"]], rule["cad_residual_m"])
                )
            else:
                raise ValueError(f"unknown PN target position rule: {kind}")

        return {
            body: [
                mapped[frame["position_rule"]].copy(),
                _normalize_quaternion(
                    _quat_multiply(
                        rotations[frame["source_joint"]],
                        np.asarray(frame["orientation_offset_wxyz"], dtype=np.float64),
                    )
                ),
            ]
            for body, frame in self.frames.items()
        }


def _make_motion_limit(mink: Any, model: Any, limits: Mapping[str, Any]) -> Any:
    class MotionLimit(mink.Limit):
        def __init__(self) -> None:
            self.joint_acceleration_enabled = _joint_acceleration_enabled(limits)
            self.previous_world_velocity = np.zeros(model.nv, dtype=np.float64)
            self.eye = np.eye(model.nv, dtype=np.float64)
            self.vmax = np.r_[
                np.full(3, float(limits["root_linear_velocity_limit_m_s"]) / math.sqrt(3.0)),
                np.full(3, float(limits["root_angular_velocity_limit_rad_s"]) / math.sqrt(3.0)),
                np.asarray(limits["joint_velocity_rad_s"], dtype=np.float64),
            ]
            self.amax = np.r_[
                np.full(3, float(limits["root_linear_acceleration_limit_m_s2"]) / math.sqrt(3.0)),
                np.full(3, float(limits["root_angular_acceleration_limit_rad_s2"]) / math.sqrt(3.0)),
                np.asarray(limits["joint_acceleration_rad_s2"], dtype=np.float64),
            ]

        def compute_qp_inequalities(self, configuration: Any, dt: float) -> Any:
            previous = self.previous_world_velocity.copy()
            previous[3:6] = _rotation(configuration.q[3:7]).inv().apply(previous[3:6])
            lower = np.maximum(-self.vmax, previous - self.amax * dt)
            upper = np.minimum(self.vmax, previous + self.amax * dt)
            if self.joint_acceleration_enabled:
                joint_q = configuration.q[7:]
                joint_a = self.amax[6:]
                distance_lower = np.maximum(joint_q - model.jnt_range[1:, 0] - 1e-5, 0.0)
                distance_upper = np.maximum(model.jnt_range[1:, 1] - joint_q - 1e-5, 0.0)
                brake_lower = (
                    np.sqrt((joint_a * dt) ** 2 + 2.0 * joint_a * distance_lower)
                    - joint_a * dt
                )
                brake_upper = (
                    np.sqrt((joint_a * dt) ** 2 + 2.0 * joint_a * distance_upper)
                    - joint_a * dt
                )
                lower[6:] = np.maximum(lower[6:], -brake_lower)
                upper[6:] = np.minimum(upper[6:], brake_upper)
            else:
                lower[6:] = -self.vmax[6:]
                upper[6:] = self.vmax[6:]
            return mink.Constraint(
                G=np.vstack([self.eye, -self.eye]),
                h=np.r_[upper * dt, -lower * dt],
            )

    return MotionLimit()


def _foot_geoms(model: Any, mujoco: Any) -> dict[str, list[int]]:
    result: dict[str, list[int]] = {}
    for side in ("left", "right"):
        result[side] = [
            i
            for i in range(model.ngeom)
            if (mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_GEOM, i) or "").startswith(
                side + "_foot_"
            )
            and model.geom_type[i] == mujoco.mjtGeom.mjGEOM_CAPSULE
        ]
        if not result[side]:
            raise ValueError(f"RP1 model has no {side} foot collision capsules")
    return result


def _make_floor_limit(
    mink: Any, mujoco: Any, model: Any, geoms: Mapping[str, list[int]], options: Mapping[str, Any]
) -> Any:
    class FloorLimit(mink.Limit):
        def compute_qp_inequalities(self, configuration: Any, dt: float) -> Any:
            rows = []
            bounds = []
            data = configuration.data
            clearance = float(options["floor_clearance_m"])
            margin = float(options["floor_braking_margin_m"])
            acceleration = float(options["floor_braking_acceleration_m_s2"])
            approach_gain = float(options["floor_approach_gain"])
            for ids in geoms.values():
                for geom in ids:
                    axis = data.geom_xmat[geom].reshape(3, 3)[:, 2]
                    half_length = float(model.geom_size[geom, 1])
                    radius = float(model.geom_size[geom, 0])
                    for sign in (-1.0, 1.0):
                        endpoint = data.geom_xpos[geom] + sign * half_length * axis
                        jac = np.zeros((3, model.nv), dtype=np.float64)
                        mujoco.mj_jac(model, data, jac, None, endpoint, model.geom_bodyid[geom])
                        rows.append(-jac[2])
                        distance = float(endpoint[2]) - radius - clearance
                        available = max(distance - margin, 0.0)
                        safe_speed = (
                            math.sqrt((acceleration * dt) ** 2 + 2.0 * acceleration * available)
                            - acceleration * dt
                        )
                        damped_distance = (
                            distance * approach_gain if distance >= 0.0 else distance
                        )
                        bounds.append(min(damped_distance, safe_speed * dt))
            return mink.Constraint(G=np.asarray(rows), h=np.asarray(bounds))

    return FloorLimit()


def _resolve_robot_xml(
    robot_xml: str | Path | None,
    calibration_path: Path,
    configured_path: str | None,
) -> Path:
    if robot_xml not in (None, ""):
        resolved = Path(robot_xml).expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"RP1 robot_xml not found: {resolved}")
        return resolved
    if configured_path:
        candidate = (calibration_path.parent / configured_path).resolve()
        if candidate.is_file():
            return candidate
    if DEFAULT_RP1_28DOF_ROBOT_XML.is_file():
        return DEFAULT_RP1_28DOF_ROBOT_XML.resolve()
    raise FileNotFoundError(
        f"cannot locate RP1 28-DoF MJCF (configured={configured_path!r}, "
        f"default={DEFAULT_RP1_28DOF_ROBOT_XML})"
    )


class PNMinkCoreSolver:
    """Pure MuJoCo + mink single-QP retargeting solver for PN -> RP1.3.2."""

    def __init__(
        self,
        calibration: str | Path = DEFAULT_PN_CALIBRATION,
        *,
        robot_xml: str | Path | None = None,
        solver_backend: str | None = None,
        verify_sha256: bool = True,
    ) -> None:
        self.calibration_path = Path(calibration).expanduser().resolve()
        self.config = json.loads(self.calibration_path.read_text(encoding="utf-8"))
        for key, defaults in (
            ("output_limits", DEFAULT_OUTPUT_LIMITS),
            ("solver", DEFAULT_SOLVER),
            ("contact", DEFAULT_CONTACT),
        ):
            self.config[key] = {**copy.deepcopy(defaults), **self.config.get(key, {})}
        if solver_backend is not None:
            self.config["solver"]["backend"] = str(solver_backend)
        self._check_parameters()

        cal = self.config["source_calibration"]
        self.model_path = _resolve_robot_xml(
            robot_xml, self.calibration_path, cal.get("robot_model_path")
        )
        if ET.parse(self.model_path).getroot().attrib.get("model") != "rp1.3.2":
            raise ValueError(f"PN calibration requires rp1.3.2 model, got {self.model_path}")
        expected_sha = cal.get("robot_model_sha256")
        if verify_sha256 and expected_sha:
            actual_sha = hashlib.sha256(self.model_path.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                raise ValueError(
                    f"RP1 model sha256 mismatch: expected {expected_sha}, got {actual_sha}"
                )

        import mink
        import mujoco

        self.mink = mink
        self.mujoco = mujoco
        self.model = mujoco.MjModel.from_xml_path(str(self.model_path))
        if (self.model.nq, self.model.nv, self.model.nu) != (35, 34, 28):
            raise ValueError("expected floating-base RP1 with 28 hinge joints (nq=35, nv=34, nu=28)")
        self.joint_names = [
            mujoco.mj_id2name(self.model, mujoco.mjtObj.mjOBJ_JOINT, i)
            for i in range(1, self.model.njnt)
        ]
        if self.joint_names != list(ROBOT_JOINT_NAMES):
            raise ValueError("RP1 model joint order differs from the 35-D reference contract")
        self.joint_lower = self.model.jnt_range[1:, 0].copy()
        self.joint_upper = self.model.jnt_range[1:, 1].copy()

        self.configuration = mink.Configuration(self.model)
        self.data = self.configuration.data
        self.adapter = PNSourceAdapter(self.config)

        task_gain = float(self.config["solver"]["task_gain"])
        self.tasks: dict[str, Any] = {}
        for body_name, entry in self.config["ik_match_table1"].items():
            # lm_damping=1 matches the original GMR / rp_teleop pn_solver FrameTask
            # construction; without it arm joints drift ~2 deg from the legacy output.
            self.tasks[body_name] = mink.FrameTask(
                frame_name=body_name,
                frame_type="body",
                position_cost=float(entry[1]),
                orientation_cost=float(entry[2]),
                lm_damping=1.0,
                gain=task_gain,
            )

        self.posture = mink.PostureTask(
            self.model, cost=float(self.config["solver"]["posture_cost"])
        )
        self.knee_joint_indices = {
            side: self.joint_names.index(side + "_knee_joint")
            for side in ("left", "right")
        }
        knee_cost = np.zeros(self.model.nv, dtype=np.float64)
        for index in self.knee_joint_indices.values():
            knee_cost[6 + index] = float(self.config["solver"]["knee_posture_cost"])
        self.knee_posture = mink.PostureTask(
            self.model, cost=knee_cost, gain=task_gain
        )

        self.geoms = _foot_geoms(self.model, mujoco)
        self.foot_body_ids = {
            side: mujoco.mj_name2id(
                self.model, mujoco.mjtObj.mjOBJ_BODY, side + "_ankle_roll_link"
            )
            for side in ("left", "right")
        }

        self.configuration.update(cal["robot_tpose_qpos"])
        self.foot_endpoint_local: dict[str, list[tuple[np.ndarray, float]]] = {}
        for side, ids in self.geoms.items():
            body = self.foot_body_ids[side]
            r = self.data.xmat[body].reshape(3, 3)
            endpoints: list[tuple[np.ndarray, float]] = []
            for geom in ids:
                axis = self.data.geom_xmat[geom].reshape(3, 3)[:, 2]
                for sign in (-1.0, 1.0):
                    p = self.data.geom_xpos[geom] + sign * self.model.geom_size[geom, 1] * axis
                    endpoints.append(
                        (r.T @ (p - self.data.xpos[body]), float(self.model.geom_size[geom, 0]))
                    )
            self.foot_endpoint_local[side] = endpoints

        self.motion_limit = _make_motion_limit(mink, self.model, self.config["output_limits"])
        self.ik_limits: list[Any] = [
            mink.ConfigurationLimit(self.model, gain=0.95),
            self.motion_limit,
        ]
        if self.config["solver"]["floor_enabled"]:
            self.ik_limits.append(
                _make_floor_limit(mink, mujoco, self.model, self.geoms, self.config["solver"])
            )
        if self.config["solver"]["collision_enabled"]:
            torso = [
                "torso_lower_collision",
                "torso_middle_collision",
                "torso_upper_collision",
            ]
            arms = {
                side: [
                    side + "_" + name + "_collision"
                    for name in ("elbow", "wrist_roll", "wrist_yaw", "wrist_pitch")
                ]
                for side in ("left", "right")
            }
            pairs = [
                (arms["left"], torso),
                (arms["right"], torso),
                (arms["left"], arms["right"]),
            ]
            self.ik_limits.append(
                mink.CollisionAvoidanceLimit(
                    self.model,
                    geom_pairs=pairs,
                    minimum_distance_from_collisions=0.005,
                    collision_detection_distance=0.04,
                )
            )
        self.reset()

    def _check_parameters(self) -> None:
        limits = self.config["output_limits"]
        _joint_acceleration_enabled(limits)
        for key in ("joint_velocity_rad_s", "joint_acceleration_rad_s2"):
            value = np.asarray(limits[key], dtype=np.float64)
            if value.shape != (28,) or not np.all(np.isfinite(value)) or np.any(value <= 0):
                raise ValueError(f"{key} must have 28 positive finite values")
            limits[key] = value.tolist()
        for key in DEFAULT_OUTPUT_LIMITS:
            if key.startswith("root_") and (
                not math.isfinite(float(limits[key])) or float(limits[key]) <= 0
            ):
                raise ValueError(f"{key} must be positive")
        if not 0.0 < float(self.config["solver"]["task_gain"]) <= 1.0:
            raise ValueError("task_gain must be in (0, 1]")
        if not isinstance(self.config["contact"]["enabled"], bool):
            raise ValueError("contact.enabled must be boolean")

    def reset(self, qpos: Any | None = None) -> None:
        q = _validated_qpos(
            IDLE_QPOS if qpos is None else qpos, self.joint_lower, self.joint_upper
        )
        self.configuration.update(q)
        self.motion_limit.previous_world_velocity[:] = 0.0
        self.posture.set_target(q)
        self.knee_posture.set_target(q)
        self._initialized = qpos is not None
        self._source_time: float | None = None
        self._previous_raw_feet: dict[str, list[np.ndarray]] | None = None
        self._contacts: dict[str, dict[str, Any]] = {
            side: {
                "active": False,
                "count": 0,
                "exit_count": 0,
                "anchor": None,
                "source_anchor": None,
            }
            for side in ("left", "right")
        }
        self.last_targets: dict[str, list[np.ndarray]] = {}
        self.last_stats: dict[str, Any] = {}

    def _target_sole_height(self, side: str, pose: list[np.ndarray]) -> float:
        p, q = pose
        rotation = _rotation(q)
        return min(
            float((p + rotation.apply(endpoint))[2] - radius)
            for endpoint, radius in self.foot_endpoint_local[side]
        )

    def sole_min_height(self) -> dict[str, float]:
        result: dict[str, float] = {}
        for side, ids in self.geoms.items():
            result[side] = min(
                float(
                    self.data.geom_xpos[g, 2]
                    - abs(self.data.geom_xmat[g].reshape(3, 3)[2, 2])
                    * self.model.geom_size[g, 1]
                    - self.model.geom_size[g, 0]
                )
                for g in ids
            )
        return result

    def _contact_targets(
        self, targets: dict[str, list[np.ndarray]], dt: float, poses: Mapping[str, Any]
    ) -> tuple[
        dict[str, list[np.ndarray]],
        dict[str, dict[str, Any]],
        dict[str, list[np.ndarray]],
        dict[str, float],
        dict[str, float],
    ]:
        cfg = self.config["contact"]
        clearance = float(self.config["solver"]["floor_clearance_m"])
        raw = {
            side: [
                np.array(poses[side.title() + "Foot"][0], dtype=np.float64, copy=True),
                _wxyz(_rotation(poses[side.title() + "Foot"][1])),
            ]
            for side in ("left", "right")
        }
        speed = {
            side: 0.0
            if self._previous_raw_feet is None
            else float(np.linalg.norm(raw[side][0] - self._previous_raw_feet[side][0]) / dt)
            for side in raw
        }
        source_offsets = self.config["source_calibration"]["source_sole_offsets_local_m"]
        raw_height = {
            side: float(
                (raw[side][0] + _rotation(raw[side][1]).apply(source_offsets[side]))[2]
            )
            - float(cfg["source_floor_height_m"])
            for side in raw
        }
        state = copy.deepcopy(self._contacts)
        if not cfg["enabled"]:
            for item in state.values():
                item.update(
                    active=False, count=0, exit_count=0, anchor=None, source_anchor=None
                )
            return targets, state, raw, raw_height, speed

        for side in raw:
            name = side + "_ankle_roll_link"
            item = state[side]
            if item["active"]:
                moved = float(np.linalg.norm(raw[side][0][:2] - item["source_anchor"][:2]))
                exit_contact = (
                    raw_height[side] > float(cfg["exit_height_m"])
                    or speed[side] > float(cfg["exit_speed_m_s"])
                    or moved > float(cfg["anchor_release_distance_m"])
                )
                item["exit_count"] = item["exit_count"] + 1 if exit_contact else 0
                if item["exit_count"] >= int(cfg["exit_frames"]):
                    item.update(
                        active=False, count=0, exit_count=0, anchor=None, source_anchor=None
                    )
            if not item["active"]:
                enter = (
                    raw_height[side] < float(cfg["enter_height_m"])
                    and speed[side] < float(cfg["enter_speed_m_s"])
                )
                item["count"] = item["count"] + 1 if enter else 0
                if item["count"] >= int(cfg["enter_frames"]):
                    mapped = targets[name]
                    rotation = _rotation(mapped[1]).as_matrix()
                    heading = math.atan2(rotation[1, 0], rotation[0, 0])
                    anchor = [mapped[0].copy(), _wxyz(Rotation.from_euler("z", heading))]
                    anchor[0][2] += clearance - self._target_sole_height(side, anchor)
                    item.update(
                        active=True,
                        anchor=anchor,
                        source_anchor=raw[side][0].copy(),
                        exit_count=0,
                    )
            if item["active"]:
                targets[name] = [v.copy() for v in item["anchor"]]
            else:
                h = self._target_sole_height(side, targets[name])
                if h < clearance:
                    targets[name][0][2] += clearance - h
        return targets, state, raw, raw_height, speed

    def _check_motion_result(
        self, velocity_world: np.ndarray, dt: float, qpos: np.ndarray
    ) -> None:
        limits = self.config["output_limits"]
        acceleration = (velocity_world - self.motion_limit.previous_world_velocity) / dt
        checks: list[tuple[str, Any, Any]] = [
            (
                "joint velocity",
                np.abs(velocity_world[6:]),
                np.asarray(limits["joint_velocity_rad_s"], dtype=np.float64),
            )
        ]
        if _joint_acceleration_enabled(limits):
            checks.append(
                (
                    "joint acceleration",
                    np.abs(acceleration[6:]),
                    np.asarray(limits["joint_acceleration_rad_s2"], dtype=np.float64),
                )
            )
        checks.extend(
            [
                (
                    "root linear velocity",
                    float(np.linalg.norm(velocity_world[:3])),
                    float(limits["root_linear_velocity_limit_m_s"]),
                ),
                (
                    "root angular velocity",
                    float(np.linalg.norm(velocity_world[3:6])),
                    float(limits["root_angular_velocity_limit_rad_s"]),
                ),
                (
                    "root linear acceleration",
                    float(np.linalg.norm(acceleration[:3])),
                    float(limits["root_linear_acceleration_limit_m_s2"]),
                ),
                (
                    "root angular acceleration",
                    float(np.linalg.norm(acceleration[3:6])),
                    float(limits["root_angular_acceleration_limit_rad_s2"]),
                ),
            ]
        )
        for label, value, maximum in checks:
            excess = np.asarray(value) - np.asarray(maximum)
            if np.any(excess > 2e-4):
                raise RuntimeError(
                    f"final IK output violated velocity/acceleration constraints: "
                    f"{label}, maximum excess {float(np.max(excess)):.9g}"
                )
        if np.any(qpos[7:] < self.joint_lower - 1e-7) or np.any(
            qpos[7:] > self.joint_upper + 1e-7
        ):
            raise RuntimeError("final IK output violated joint limits")

    def retarget(
        self,
        poses: Mapping[str, Any],
        dt: float = 0.02,
        source_time_s: float | None = None,
    ) -> np.ndarray:
        started = time.perf_counter()
        dt = float(dt)
        if not math.isfinite(dt) or not 0.001 <= dt <= 0.1:
            raise ValueError("dt must be a finite output period between 0.001 and 0.1 s")
        if source_time_s is not None:
            source_time_s = float(source_time_s)
            if not math.isfinite(source_time_s) or (
                self._source_time is not None
                and source_time_s < self._source_time - 1e-9
            ):
                raise ValueError("source time must be finite and cannot go backwards")

        pn_poses = normalize_pn_pose_dict(poses)
        targets = self.adapter.target_frames(pn_poses)
        knee_flexion = pn_knee_flexion(pn_poses)
        contact_dt = (
            dt
            if self._source_time is None or source_time_s is None
            else max(source_time_s - self._source_time, 0.001)
        )
        targets, contact_state, raw_feet, raw_height, raw_speed = self._contact_targets(
            targets, contact_dt, pn_poses
        )

        rollback_q = self.configuration.q.copy()
        previous = rollback_q.copy()
        if not self._initialized:
            initial = previous.copy()
            initial[:3], initial[3:7] = targets["base_link"]
            pitch = self.adapter.torso_compensation_angle(pn_poses)
            initial[7 + self.joint_names.index("left_hip_pitch_joint")] -= pitch
            initial[7 + self.joint_names.index("right_hip_pitch_joint")] += pitch
            self.configuration.update(initial)
            minimum = min(self.sole_min_height().values())
            initial[2] += max(
                0.0,
                float(self.config["solver"]["floor_clearance_m"])
                + float(self.config["solver"]["floor_braking_margin_m"])
                - minimum,
            )
            self.configuration.update(initial)
            previous = initial.copy()

        preprocess_ms = (time.perf_counter() - started) * 1000.0
        knee_target = self.configuration.q.copy()
        for side, sign in (("left", -1.0), ("right", 1.0)):
            index = self.knee_joint_indices[side]
            knee_target[7 + index] = np.clip(
                sign * knee_flexion[side],
                self.joint_lower[index] + 1e-5,
                self.joint_upper[index] - 1e-5,
            )
        self.knee_posture.set_target(knee_target)

        has_support = any(item["active"] for item in contact_state.values())
        for name, task in self.tasks.items():
            pos, quat = targets[name]
            task.set_target(
                self.mink.SE3.from_rotation_and_translation(self.mink.SO3(quat), pos)
            )
            entry = self.config["ik_match_table1"][name]
            side = (
                "left"
                if name.startswith("left_")
                else "right"
                if name.startswith("right_")
                else None
            )
            planted = (
                side is not None
                and name.endswith("ankle_roll_link")
                and contact_state[side]["active"]
            )
            position_cost = (
                float(self.config["contact"]["position_cost"]) if planted else float(entry[1])
            )
            if name == "base_link" and has_support:
                position_cost = float(self.config["solver"]["stance_root_position_cost"])
            task.set_position_cost(position_cost)
            task.set_orientation_cost(
                float(self.config["contact"]["orientation_cost"]) if planted else float(entry[2])
            )

        solve_start = time.perf_counter()
        backend = str(self.config["solver"]["backend"])
        solver_kwargs: dict[str, Any] = (
            {"primal_tol": 1e-9, "dual_tol": 1e-9} if backend == "daqp" else {}
        )
        try:
            velocity = self.mink.solve_ik(
                self.configuration,
                list(self.tasks.values()) + [self.posture, self.knee_posture],
                dt,
                solver=backend,
                damping=float(self.config["solver"]["damping"]),
                safety_break=True,
                limits=self.ik_limits,
                **solver_kwargs,
            )
            self.configuration.integrate_inplace(velocity, dt)
            q = self.configuration.q.copy()
            if not np.all(np.isfinite(q)):
                raise RuntimeError("mink produced a non-finite reference")
            # Normalize root quaternion to unit length.
            q_norm = float(np.linalg.norm(q[3:7]))
            if q_norm < 1e-8:
                raise RuntimeError("mink produced a zero root quaternion")
            q[3:7] /= q_norm
            actual_v = np.empty(self.model.nv, dtype=np.float64)
            self.mujoco.mj_differentiatePos(self.model, actual_v, dt, previous, q)
            actual_v[3:6] = _rotation(previous[3:7]).apply(actual_v[3:6])
            self._check_motion_result(actual_v, dt, q)
        except Exception:
            self.configuration.update(rollback_q)
            raise

        solver_ms = (time.perf_counter() - solve_start) * 1000.0
        self.motion_limit.previous_world_velocity = actual_v.copy()
        self._contacts = contact_state
        self._previous_raw_feet = raw_feet
        self._source_time = source_time_s
        self._initialized = True
        self.last_targets = {
            name: [pos.copy(), quat.copy()] for name, (pos, quat) in targets.items()
        }
        self.last_stats = {
            "preprocess_ms": preprocess_ms,
            "solver_ms": solver_ms,
            "total_ms": (time.perf_counter() - started) * 1000.0,
            "qp_solves": 1,
            "contacts": {s: bool(contact_state[s]["active"]) for s in contact_state},
            "robot_sole_min_height_m": self.sole_min_height(),
            "joint_speed_max_rad_s": float(np.max(np.abs(actual_v[6:]))),
            "root_linear_speed_m_s": float(np.linalg.norm(actual_v[:3])),
            "root_angular_speed_rad_s": float(np.linalg.norm(actual_v[3:6])),
        }
        return q


class PNMinkBodyRetargeter:
    """BodyRetargeter backed by :class:`PNMinkCoreSolver` over an execution lane."""

    def __init__(
        self,
        *,
        calibration: str | Path = DEFAULT_PN_CALIBRATION,
        robot_xml: str | Path | None = None,
        dt: float = 0.02,
        execution: ExecutionMode = "inproc",
        python: str | Path | None = None,
        solver_backend: str | None = None,
        verify_sha256: bool = True,
        timeout_ms: float = 1000.0,
        startup_timeout_ms: float = 30000.0,
    ) -> None:
        if execution not in ("inproc", "spawn", "external_python"):
            raise ValueError(
                f"PNMinkBodyRetargeter execution must be inproc, spawn, or external_python, got {execution!r}"
            )
        self.calibration_path = Path(calibration).expanduser().resolve()
        self.robot_xml = None if robot_xml in (None, "") else Path(robot_xml).expanduser().resolve()
        self.dt = float(dt)
        if not math.isfinite(self.dt) or not 0.001 <= self.dt <= 0.1:
            raise ValueError("dt must be between 0.001 and 0.1 s")
        self.execution: ExecutionMode = execution
        self.python = None if python in (None, "") else str(Path(python).expanduser())
        if self.execution == "external_python" and not self.python:
            raise ValueError("PNMinkBodyRetargeter execution='external_python' requires python")
        self.solver_backend = solver_backend
        self.verify_sha256 = bool(verify_sha256)
        self.timeout_s = float(timeout_ms) / 1000.0
        self.startup_timeout_s = float(startup_timeout_ms) / 1000.0

        self._core: PNMinkCoreSolver | None = None
        self._lane: ExecutionLane | None = None
        self._pending_reset = False
        self._last_duration_ms: float | None = None
        self._last_stats: dict[str, Any] = {}

    @property
    def last_gmr_duration_ms(self) -> float | None:
        return self._last_duration_ms

    @property
    def last_stats(self) -> dict[str, Any]:
        return dict(self._last_stats)

    def start(self) -> None:
        """Start the underlying solver or execution lane (idempotent)."""

        if self.execution == "inproc":
            if self._core is None:
                self._core = PNMinkCoreSolver(
                    calibration=self.calibration_path,
                    robot_xml=self.robot_xml,
                    solver_backend=self.solver_backend,
                    verify_sha256=self.verify_sha256,
                )
            return

        if self._lane is not None:
            if self._lane.is_alive:
                return
            dead_lane = self._lane
            self._lane = None
            dead_lane.close()
        if self.execution == "spawn":
            worker_kwargs: dict[str, Any] = {
                "calibration": str(self.calibration_path),
                "robot_xml": None if self.robot_xml is None else str(self.robot_xml),
                "solver_backend": self.solver_backend,
                "verify_sha256": self.verify_sha256,
                "dt": self.dt,
            }
            lane: ExecutionLane = SpawnLane(
                _WORKER_FACTORY_PATH,
                worker_kwargs=worker_kwargs,
                startup_timeout_s=self.startup_timeout_s,
                call_timeout_s=self.timeout_s,
            )
        else:
            assert self.python is not None
            args = [
                "--calibration",
                str(self.calibration_path),
                "--dt",
                str(self.dt),
            ]
            if self.robot_xml is not None:
                args.extend(["--robot-xml", str(self.robot_xml)])
            if self.solver_backend is not None:
                args.extend(["--solver-backend", str(self.solver_backend)])
            if not self.verify_sha256:
                args.append("--no-verify-sha256")
            lane = ExternalPythonLane(
                python=self.python,
                worker_script=_WORKER_SCRIPT,
                worker_args=args,
                startup_timeout_s=self.startup_timeout_s,
                call_timeout_s=self.timeout_s,
            )
        try:
            lane.start()
        except Exception:
            lane.close()
            raise
        self._lane = lane

    def reset(self, qpos: Any | None = None) -> None:
        """Reset solver continuity (immediately inproc, or on next frame over IPC)."""

        if self.execution == "inproc":
            if self._core is not None:
                self._core.reset(qpos)
        else:
            self._pending_reset = True

    def on_tracking_lost(self) -> None:
        """Reset solver continuity after tracking loss."""

        self.reset()

    def retarget(
        self,
        aligned_poses: Mapping[str, Any],
        *,
        dt: float | None = None,
        source_time_s: float | None = None,
    ) -> np.ndarray:
        """Retarget PN (21-joint) or PICO (24-joint) world poses to a 35-D RP1 qpos."""

        step_dt = self.dt if dt is None else float(dt)
        if not math.isfinite(step_dt) or not 0.001 <= step_dt <= 0.1:
            raise ValueError("dt must be a finite output period between 0.001 and 0.1 s")
        if source_time_s is not None:
            source_time_s = float(source_time_s)
            if not math.isfinite(source_time_s):
                raise ValueError("source_time_s must be finite")
        self._last_duration_ms = None
        started_ns = time.perf_counter_ns()
        try:
            self.start()
            if self.execution == "inproc":
                assert self._core is not None
                qpos = self._core.retarget(
                    aligned_poses, dt=step_dt, source_time_s=source_time_s
                )
                self._last_stats = dict(self._core.last_stats)
                return qpos

            assert self._lane is not None
            positions, quaternions = pack_pn_poses(aligned_poses)
            meta: dict[str, Any] = {"dt": step_dt}
            if source_time_s is not None:
                meta["source_time_s"] = float(source_time_s)
            result = self._lane.call(
                {"positions": positions, "quaternions_wxyz": quaternions},
                meta=meta,
                reset=self._pending_reset,
                timeout_s=self.timeout_s,
            )
            self._pending_reset = False
            self._last_stats = dict(result.meta.get("stats") or {})
            return np.asarray(result.arrays["qpos"], dtype=np.float64).reshape(-1)
        finally:
            self._last_duration_ms = (time.perf_counter_ns() - started_ns) / 1_000_000.0

    def scaled_human_poses(self, aligned_poses: Mapping[str, Any]) -> Mapping[str, Any] | None:
        del aligned_poses
        return None

    def scale_for_anchor(self, anchor: str) -> float:
        return scale_from_table({}, anchor)

    def visualization_source(self) -> Any:
        return self._core

    def close(self) -> None:
        lane = self._lane
        self._lane = None
        if lane is not None:
            lane.close()
        self._core = None
        self._pending_reset = False
