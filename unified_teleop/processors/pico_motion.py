"""PICO / XRobot 24-point poses to HHTools canonical human joints.

Coordinates stay metres and Z-up. Only names, parent order, and quaternion
storage differ from the teleop contract.
"""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np

from ..contract import BODY_JOINT_NAMES


# HHTools ik_map / canonical_human.yaml names. Left_Shoulder is the upper arm,
# not Left_Collar.
PICO_TO_CANONICAL: dict[str, str] = {
    "Pelvis": "hips",
    "Spine1": "spine",
    "Spine3": "chest",
    "Neck": "neck",
    "Head": "head",
    "Left_Shoulder": "left_shoulder",
    "Left_Elbow": "left_elbow",
    "Left_Wrist": "left_wrist",
    "Right_Shoulder": "right_shoulder",
    "Right_Elbow": "right_elbow",
    "Right_Wrist": "right_wrist",
    "Left_Hip": "left_hip",
    "Left_Knee": "left_knee",
    "Left_Ankle": "left_ankle",
    "Left_Foot": "left_foot",
    "Right_Hip": "right_hip",
    "Right_Knee": "right_knee",
    "Right_Ankle": "right_ankle",
    "Right_Foot": "right_foot",
}

CANONICAL_TO_PICO: dict[str, str] = {canonical: pico for pico, canonical in PICO_TO_CANONICAL.items()}

CANONICAL_JOINT_ORDER: tuple[str, ...] = (
    "hips",
    "spine",
    "chest",
    "neck",
    "head",
    "left_shoulder",
    "left_elbow",
    "left_wrist",
    "right_shoulder",
    "right_elbow",
    "right_wrist",
    "left_hip",
    "left_knee",
    "left_ankle",
    "left_foot",
    "right_hip",
    "right_knee",
    "right_ankle",
    "right_foot",
)

CANONICAL_PARENTS: dict[str, str | None] = {
    "hips": None,
    "spine": "hips",
    "chest": "spine",
    "neck": "chest",
    "head": "neck",
    "left_shoulder": "chest",
    "left_elbow": "left_shoulder",
    "left_wrist": "left_elbow",
    "right_shoulder": "chest",
    "right_elbow": "right_shoulder",
    "right_wrist": "right_elbow",
    "left_hip": "hips",
    "left_knee": "left_hip",
    "left_ankle": "left_knee",
    "left_foot": "left_ankle",
    "right_hip": "hips",
    "right_knee": "right_hip",
    "right_ankle": "right_knee",
    "right_foot": "right_ankle",
}

# SMPL parent indices in BODY_JOINT_NAMES order.
PICO_PARENT_INDICES: tuple[int, ...] = (
    -1, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 12, 13, 14, 16, 17, 18, 19, 20, 21,
)


def wxyz_to_xyzw(quaternion: Any) -> np.ndarray:
    values = np.asarray(quaternion, dtype=np.float64).reshape(4)
    return np.asarray((values[1], values[2], values[3], values[0]), dtype=np.float64)


def xyzw_to_wxyz(quaternion: Any) -> np.ndarray:
    values = np.asarray(quaternion, dtype=np.float64).reshape(4)
    return np.asarray((values[3], values[0], values[1], values[2]), dtype=np.float64)


def _pose_arrays(body: Mapping[str, Any], names: tuple[str, ...]) -> tuple[np.ndarray, np.ndarray]:
    positions = np.empty((len(names), 3), dtype=np.float64)
    quaternions = np.empty((len(names), 4), dtype=np.float64)
    for index, name in enumerate(names):
        pose = body.get(name)
        if pose is None:
            raise ValueError(f"body pose is missing {name!r}")
        position = np.asarray(pose[0], dtype=np.float64).reshape(-1)
        quaternion = np.asarray(pose[1], dtype=np.float64).reshape(-1)
        if position.shape != (3,) or quaternion.shape != (4,):
            raise ValueError(f"body pose {name!r} has an invalid shape")
        if not np.all(np.isfinite(position)) or not np.all(np.isfinite(quaternion)):
            raise ValueError(f"body pose {name!r} contains a non-finite value")
        positions[index] = position
        quaternions[index] = quaternion
    return positions, quaternions


def pico_pose_arrays(body: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(24, 3)`` positions and ``(24, 4)`` wxyz quaternions."""

    return _pose_arrays(body, BODY_JOINT_NAMES)


def canonical_pose_arrays(body: Mapping[str, Any]) -> tuple[list[str], np.ndarray, np.ndarray, list[int]]:
    """Map a PICO named-pose dict onto HHTools canonical joints."""

    names = list(CANONICAL_JOINT_ORDER)
    positions = np.empty((len(names), 3), dtype=np.float64)
    quaternions_xyzw = np.empty((len(names), 4), dtype=np.float64)
    for index, canonical in enumerate(names):
        pico = CANONICAL_TO_PICO[canonical]
        pose = body.get(pico)
        if pose is None:
            raise ValueError(f"body pose is missing {pico!r} for canonical {canonical!r}")
        position = np.asarray(pose[0], dtype=np.float64).reshape(-1)
        quaternion = np.asarray(pose[1], dtype=np.float64).reshape(-1)
        if position.shape != (3,) or quaternion.shape != (4,):
            raise ValueError(f"body pose {pico!r} has an invalid shape")
        positions[index] = position
        quaternions_xyzw[index] = wxyz_to_xyzw(quaternion)
    parent_indices = [
        -1 if CANONICAL_PARENTS[name] is None else names.index(CANONICAL_PARENTS[name])
        for name in names
    ]
    return names, positions, quaternions_xyzw, parent_indices


def canonical_scaled_to_pico(
    joint_names: tuple[str, ...] | list[str],
    transforms: Any,
) -> dict[str, list[np.ndarray]]:
    """Convert HHTools scaled effectors ``(N, 7)`` xyz+xyzw back to PICO names."""

    array = np.asarray(transforms, dtype=np.float64)
    if array.ndim != 2 or array.shape[1] != 7:
        raise ValueError("scaled transforms must have shape (N, 7)")
    if len(joint_names) != array.shape[0]:
        raise ValueError("scaled transform count does not match joint names")
    result: dict[str, list[np.ndarray]] = {}
    for name, row in zip(joint_names, array):
        pico = CANONICAL_TO_PICO.get(str(name), str(name) if str(name) in BODY_JOINT_NAMES else "")
        if not pico or not np.all(np.isfinite(row)):
            continue
        result[pico] = [row[:3].copy(), xyzw_to_wxyz(row[3:7])]
    return result
