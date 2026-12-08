"""MuJoCo forward kinematics for sim2real-compatible RP1 references."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np


# Canonical policy order from sim2real/config/robots/rp1.py:
# RP1_24DOF_JOINT_NAMES at sim2real-rp1 commit 22e1c97f.
RP1_24DOF_JOINT_NAMES = (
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
    "right_shoulder_pitch_joint",
    "right_shoulder_roll_joint",
    "right_shoulder_yaw_joint",
    "right_elbow_joint",
    "right_wrist_roll_joint",
)

RP1_24DOF_BODY_NAMES = (
    "base_link",
    "left_hip_pitch_link", "left_hip_roll_link", "left_hip_yaw_link",
    "left_knee_link", "left_ankle_pitch_link", "left_ankle_roll_link", "left_toe_link",
    "right_hip_pitch_link", "right_hip_roll_link", "right_hip_yaw_link",
    "right_knee_link", "right_ankle_pitch_link", "right_ankle_roll_link", "right_toe_link",
    "waist_roll_link", "waist_yaw_link",
    "left_shoulder_pitch_link", "left_shoulder_roll_link", "left_shoulder_yaw_link",
    "left_elbow_link", "left_wrist_roll_link",
    "right_shoulder_pitch_link", "right_shoulder_roll_link", "right_shoulder_yaw_link",
    "right_elbow_link", "right_wrist_roll_link",
)

# Canonical 28-DoF policy order from sim2real/config/robots/rp1.py (RP1_JOINT_NAMES).
# Extra four joints vs 24-DoF: left/right wrist yaw and pitch.
RP1_28DOF_JOINT_NAMES = (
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

RP1_28DOF_BODY_NAMES = (
    "base_link",
    "left_hip_pitch_link", "left_hip_roll_link", "left_hip_yaw_link",
    "left_knee_link", "left_ankle_pitch_link", "left_ankle_roll_link", "left_toe_link",
    "right_hip_pitch_link", "right_hip_roll_link", "right_hip_yaw_link",
    "right_knee_link", "right_ankle_pitch_link", "right_ankle_roll_link", "right_toe_link",
    "waist_roll_link", "waist_yaw_link",
    "left_shoulder_pitch_link", "left_shoulder_roll_link", "left_shoulder_yaw_link",
    "left_elbow_link", "left_wrist_roll_link", "left_wrist_yaw_link", "left_wrist_pitch_link",
    "right_shoulder_pitch_link", "right_shoulder_roll_link", "right_shoulder_yaw_link",
    "right_elbow_link", "right_wrist_roll_link", "right_wrist_yaw_link", "right_wrist_pitch_link",
)

# PartyMimic sparse5 uses waist yaw as the head-orientation proxy and
# tracks the terminal wrist pitch links on RP1.
RP1_SPARSE5_BODY_NAMES = (
    "base_link",
    "waist_yaw_link",
    "left_wrist_pitch_link",
    "right_wrist_pitch_link",
    "left_ankle_roll_link",
    "right_ankle_roll_link",
)

_RP1_LAYOUTS = {
    24: (RP1_24DOF_JOINT_NAMES, RP1_24DOF_BODY_NAMES),
    28: (RP1_28DOF_JOINT_NAMES, RP1_28DOF_BODY_NAMES),
}


def resolve_rp1_layout(
    *,
    target_robot: str | None = None,
    joint_count: int | None = None,
    joint_names: tuple[str, ...] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return canonical RP1 joint and FK body names for 24-DoF or 28-DoF."""

    if joint_names is not None:
        names = tuple(str(name) for name in joint_names)
        for joints, bodies in _RP1_LAYOUTS.values():
            if names == joints:
                return joints, bodies
        raise ValueError(f"unsupported RP1 joint order: {names!r}")
    count = None if joint_count is None else int(joint_count)
    robot = "" if target_robot is None else str(target_robot)
    if count is None and "28" in robot:
        count = 28
    if count is None:
        count = 24
    if count not in _RP1_LAYOUTS:
        raise ValueError("RP1 joint_count must be 24 or 28")
    return _RP1_LAYOUTS[count]


def assert_rp1_visualization_layout(joint_names: tuple[str, ...], body_names: tuple[str, ...]) -> None:
    joints, bodies = resolve_rp1_layout(joint_names=tuple(joint_names))
    if tuple(body_names) != bodies:
        raise ValueError(
            f"visualization robot config body order must match the RP1 {len(joints)}-DoF contract"
        )


class MuJoCoFKReferenceBuilder:
    """Validate an RP1 model and generate robot body poses from floating-base qpos."""

    def __init__(
        self,
        robot_xml: str | Path,
        *,
        mujoco_module: Any | None = None,
        expected_joint_names: tuple[str, ...] = RP1_24DOF_JOINT_NAMES,
        expected_body_names: tuple[str, ...] = RP1_24DOF_BODY_NAMES,
    ) -> None:
        self.robot_xml = Path(robot_xml).expanduser().resolve()
        self.mujoco = mujoco_module or self._import_mujoco()
        self.model = self.mujoco.MjModel.from_xml_path(str(self.robot_xml))
        self.joint_names = tuple(expected_joint_names)
        self.body_names = tuple(expected_body_names)
        self._validate_model()
        self._body_ids = self._resolve_bodies()

    @staticmethod
    def _import_mujoco() -> Any:
        try:
            import mujoco
        except ImportError as exc:  # pragma: no cover - environment-specific
            raise ImportError(
                "MuJoCo is required when rp1_gmr.build_fk_reference is enabled"
            ) from exc
        return mujoco

    def _validate_model(self) -> None:
        expected_nq = 7 + len(self.joint_names)
        if int(self.model.nq) != expected_nq:
            raise ValueError(
                f"RP1 FK model must have nq={expected_nq}, got {self.model.nq}"
            )

        free_type = int(self.mujoco.mjtJoint.mjJNT_FREE)
        ordered: list[tuple[int, str]] = []
        free_joints: list[tuple[int, int]] = []
        for joint_id in range(int(self.model.njnt)):
            name = self.mujoco.mj_id2name(
                self.model, self.mujoco.mjtObj.mjOBJ_JOINT, joint_id
            )
            joint_type = int(self.model.jnt_type[joint_id])
            qpos_address = int(self.model.jnt_qposadr[joint_id])
            if joint_type == free_type:
                free_joints.append((joint_id, qpos_address))
            elif name:
                ordered.append((qpos_address, str(name)))

        if len(free_joints) != 1 or free_joints[0][1] != 0:
            raise ValueError("RP1 FK model must have exactly one free joint at qpos[0:7]")
        actual_names = tuple(name for _, name in sorted(ordered))
        if actual_names != self.joint_names:
            raise ValueError(
                f"RP1 FK joint order does not match the canonical {len(self.joint_names)}-DoF "
                f"policy order: got {actual_names!r}"
            )
        actual_addresses = tuple(address for address, _ in sorted(ordered))
        if actual_addresses != tuple(range(7, expected_nq)):
            raise ValueError(
                f"RP1 FK actuated joints must occupy contiguous qpos addresses 7:{expected_nq}"
            )

    def _resolve_bodies(self) -> tuple[int, ...]:
        ids: list[int] = []
        for expected_name in self.body_names:
            body_id = self.mujoco.mj_name2id(
                self.model, self.mujoco.mjtObj.mjOBJ_BODY, expected_name
            )
            if body_id < 0:
                raise ValueError(f"RP1 FK model is missing canonical body {expected_name!r}")
            ids.append(int(body_id))
        return tuple(ids)

    def __call__(self, qpos: Any, _frame: Any = None, *, dtype: Any = np.float32) -> dict[str, Any]:
        qpos_array = np.asarray(qpos, dtype=np.float64).reshape(-1)
        expected_qpos = 7 + len(self.joint_names)
        if qpos_array.shape != (expected_qpos,):
            raise ValueError(f"RP1 FK requires a {expected_qpos}-value qpos, got {qpos_array.shape}")
        if not np.all(np.isfinite(qpos_array)):
            raise ValueError("RP1 FK qpos contains non-finite values")

        data = self.mujoco.MjData(self.model)
        data.qpos[:] = qpos_array
        self.mujoco.mj_forward(self.model, data)
        body_pos_w = np.asarray(data.xpos[list(self._body_ids)], dtype=dtype).copy()
        body_quat_w = np.asarray(data.xquat[list(self._body_ids)], dtype=dtype).copy()
        return {
            "body_position": body_pos_w,
            "body_orientation": body_quat_w,
            "metadata": {
                "joint_names": self.joint_names,
                "body_names": self.body_names,
                "qpos": qpos_array.astype(np.float32),
            },
        }


class RP1Sparse5ReferenceBuilder:
    """Convert one 28-DoF RP1 reference to six world poses in PartyMimic order."""

    def __init__(self, robot_xml: str | Path) -> None:
        self._fk = MuJoCoFKReferenceBuilder(
            robot_xml,
            expected_joint_names=RP1_28DOF_JOINT_NAMES,
            expected_body_names=RP1_SPARSE5_BODY_NAMES,
        )

    def __call__(self, qpos: Any) -> np.ndarray:
        values = np.asarray(qpos, dtype=np.float64)
        width = 7 + len(RP1_28DOF_JOINT_NAMES)
        if values.shape != (width,):
            raise ValueError(f"RP1 sparse5 requires a flat {width}-value reference, got {values.shape}")
        if not np.isclose(np.linalg.norm(values[3:7]), 1.0, rtol=0.0, atol=1e-5):
            raise ValueError("RP1 sparse5 requires a unit root quaternion in wxyz order")
        poses = self._fk(values)
        return np.concatenate((poses["body_position"], poses["body_orientation"]), axis=1)
