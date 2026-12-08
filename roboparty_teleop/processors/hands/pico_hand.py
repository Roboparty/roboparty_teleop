"""Convert canonical and OpenXR PICO hand poses into RPHand retargeting landmarks."""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np


CANONICAL_HAND_JOINT_COUNT = 26
WRIST_INDEX = 0
HAND_POINT_INDICES = (WRIST_INDEX, 5, 10, 15, 20, 25)
# SDK/OpenXR is palm-first (0=Palm, 1=Wrist); canonical hand is wrist-first (0=Wrist, 1=Palm).
OPENXR_TO_CANONICAL_ORDER = (1, 0, *range(2, CANONICAL_HAND_JOINT_COUNT))

# GR00T's default openxr_arm_frame path applies three fixed rotations:
# COORD_ROT_<side> @ T_TO_UNITREE_HAND @ T_ROBOT_OPENXR.  These are the
# algebraically equivalent products, applied once after removing wrist pose.
RP_HAND_BASIS = {
    "left": np.diag([1.0, -1.0, -1.0]).astype(np.float32),
    "right": np.diag([-1.0, 1.0, -1.0]).astype(np.float32),
}


def canonical_pose(raw: Sequence[Any]) -> tuple[float, float, float, float, float, float, float]:
    """Convert raw OpenXR/XRobot ``[x, y, z, qx, qy, qz, qw]`` to canonical ``xrobot_right_handed`` wxyz."""
    values = tuple(float(v) for v in raw)
    if len(values) != 7 or not all(math.isfinite(v) for v in values):
        raise ValueError("XRobot pose requires finite xyz + xyzw")
    x, y, z, qx, qy, qz, qw = values
    norm = math.hypot(qx, qy, qz, qw)
    if norm < 1e-8:
        raise ValueError("Zero XRobot quaternion")
    h = math.sqrt(0.5) / norm
    return (x, -z, y, h * (qw - qx), h * (qx + qw), h * (qy - qz), h * (qz + qy))


def quaternion_xyzw_to_matrix(quaternion) -> np.ndarray:
    """Return a 3x3 rotation matrix for an ``[x, y, z, w]`` quaternion."""
    q = np.asarray(quaternion, dtype=np.float64).reshape(4)
    norm = float(np.linalg.norm(q))
    if not np.isfinite(norm) or norm < 1e-8:
        raise ValueError("wrist quaternion must be finite and non-zero")
    x, y, z, w = q / norm
    return np.asarray(
        [
            [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
            [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
            [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
        ],
        dtype=np.float32,
    )


def canonical_hand_to_points(hand_tracking_state, side: str) -> np.ndarray:
    """Convert canonical PICO poses to wrist/thumb/index/middle/ring/pinky positions.

    Input rows are ``[x, y, z, qx, qy, qz, qw]`` in ``xrobot_right_handed``.
    Canonical index 0 is the wrist and index 1 is the palm. Output is ``(6, 3)``
    in metres in the side-specific RPHand wrist frame.
    """
    if side not in RP_HAND_BASIS:
        raise ValueError(f"side must be 'left' or 'right', got {side!r}")

    state = np.asarray(hand_tracking_state, dtype=np.float32)
    expected_shape = (CANONICAL_HAND_JOINT_COUNT, 7)
    if state.shape != expected_shape:
        raise ValueError(
            f"hand tracking state must have shape {expected_shape}, got {state.shape}"
        )
    if not np.all(np.isfinite(state)):
        raise ValueError("hand tracking state contains non-finite values")

    wrist_position = state[WRIST_INDEX, :3]
    wrist_rotation = quaternion_xyzw_to_matrix(state[WRIST_INDEX, 3:7])
    dexpilot_positions = state[list(HAND_POINT_INDICES), :3]
    wrist_local = (dexpilot_positions - wrist_position) @ wrist_rotation
    return (wrist_local @ RP_HAND_BASIS[side].T).astype(np.float32)


def openxr_hand_to_points(raw_poses: Sequence[Sequence[Any]], side: str) -> np.ndarray:
    """Convert raw OpenXR palm-first 26 ``[x, y, z, qx, qy, qz, qw]`` poses to ``(6, 3)`` RPHand points."""
    if len(raw_poses) != CANONICAL_HAND_JOINT_COUNT:
        raise ValueError(
            f"OpenXR hand tracking requires {CANONICAL_HAND_JOINT_COUNT} poses, got {len(raw_poses)}"
        )
    canonical = tuple(canonical_pose(raw_poses[i]) for i in OPENXR_TO_CANONICAL_ORDER)
    # canonical_pose returns (x, y, z, qw, qx, qy, qz); hand geometry consumes xyzw.
    poses_xyzw = tuple(p[:3] + p[4:] + p[3:4] for p in canonical)
    return canonical_hand_to_points(poses_xyzw, side)


def hand_state_to_points(hand_state: Any, side: str) -> np.ndarray:
    """Convert a canonical :class:`HandState` (26 wrist-first ``PoseState``s) to ``(6, 3)`` RPHand points."""
    joints = getattr(hand_state, "joints", None)
    if joints is None or len(joints) != CANONICAL_HAND_JOINT_COUNT:
        raise ValueError(f"HandState must contain {CANONICAL_HAND_JOINT_COUNT} PoseState joints")
    rows = np.empty((CANONICAL_HAND_JOINT_COUNT, 7), dtype=np.float32)
    for idx, pose in enumerate(joints):
        pos = pose.position
        qw, qx, qy, qz = pose.quaternion_wxyz
        rows[idx, 0:3] = pos
        rows[idx, 3:7] = (qx, qy, qz, qw)
    return canonical_hand_to_points(rows, side)
