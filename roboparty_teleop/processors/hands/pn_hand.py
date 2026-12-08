"""PN 20-joint local FK, fingertip completion, and side-specific RPHand basis."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

import numpy as np


PN_HAND_FINGERS = ("Thumb", "Index", "Middle", "Ring", "Pinky")
DEFAULT_PN_HAND_TIP_LENGTHS = (0.025, 0.022, 0.025, 0.023, 0.020)
NATIVE_TO_CANONICAL = np.asarray(((0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), dtype=np.float64)
DEFAULT_PN_HAND_BASIS = {
    "left": np.asarray(((0.0, 0.0, 1.0), (0.0, -1.0, 0.0), (1.0, 0.0, 0.0)), dtype=np.float64),
    "right": np.asarray(((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0)), dtype=np.float64),
}


def _quat(value) -> np.ndarray:
    q = np.asarray(value, dtype=np.float64).reshape(-1)
    if q.shape != (4,) or not np.all(np.isfinite(q)):
        raise ValueError("PN quaternion must contain four finite values")
    norm = float(np.linalg.norm(q))
    if norm < 1e-8:
        raise ValueError("PN quaternion must have non-zero norm")
    return q / norm


def _mul(left, right) -> np.ndarray:
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return np.asarray(
        (
            lw * rw - lx * rx - ly * ry - lz * rz,
            lw * rx + lx * rw + ly * rz - lz * ry,
            lw * ry - lx * rz + ly * rw + lz * rx,
            lw * rz + lx * ry - ly * rx + lz * rw,
        ),
        dtype=np.float64,
    )


def _rotate(q, vector) -> np.ndarray:
    q = _quat(q)
    pure = np.asarray((0.0, *np.asarray(vector, dtype=np.float64)), dtype=np.float64)
    return _mul(_mul(q, pure), (q[0], -q[1], -q[2], -q[3]))[1:]


def native_pose_to_canonical(position_cm, rotation_wxyz) -> tuple[np.ndarray, np.ndarray]:
    """Convert PN native (+X left, +Y up, +Z forward, cm) to ROS axes."""
    position = np.asarray(position_cm, dtype=np.float64).reshape(-1)
    if position.shape != (3,) or not np.all(np.isfinite(position)):
        raise ValueError("PN native position must contain three finite cm values")
    q = _quat(rotation_wxyz)
    return NATIVE_TO_CANONICAL @ position / 100.0, _quat((q[0], q[3], q[1], q[2]))


def _pose_parts(value: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    position = np.asarray(value["position"], dtype=np.float64).reshape(-1)
    if position.shape != (3,) or not np.all(np.isfinite(position)):
        raise ValueError("PN joint position must contain three finite values")
    wxyz = value.get("wxyz", value.get("quaternion_wxyz"))
    return position, _quat(wxyz)


def world_from_local(
    joints: Mapping[str, Any],
    *,
    position_scale: float = 0.01,
    parents: Mapping[str, str | None] | None = None,
    native_axes: bool = False,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Resolve local PN poses into world metres and wxyz quaternions."""
    if not math.isfinite(float(position_scale)) or position_scale <= 0:
        raise ValueError("position_scale must be finite and positive")
    parent_map = dict(parents or {})
    for name, value in joints.items():
        parent_map.setdefault(name, value["parent"])
    resolved: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    visiting: set[str] = set()

    def resolve(name: str) -> tuple[np.ndarray, np.ndarray]:
        if name in resolved:
            return resolved[name]
        if name in visiting or name not in joints:
            raise ValueError(f"missing or cyclic PN joint {name!r}")
        visiting.add(name)
        position, rotation = _pose_parts(joints[name])
        if native_axes:
            position, rotation = native_pose_to_canonical(position, rotation)
            scale = 1.0
        else:
            scale = float(position_scale)
        parent = parent_map.get(name)
        if parent is None:
            world_position, world_rotation = position * scale, rotation
        else:
            parent_position, parent_rotation = resolve(parent)
            world_position = parent_position + _rotate(parent_rotation, position * scale)
            world_rotation = _mul(parent_rotation, rotation)
        visiting.remove(name)
        resolved[name] = (world_position, _quat(world_rotation))
        return resolved[name]

    for name in joints:
        resolve(str(name))
    return resolved


def pn_hand_to_points(
    joints: Mapping[str, Any],
    side: str,
    *,
    options: Mapping[str, Any] | None = None,
) -> np.ndarray:
    """Convert PN 20-joint local hand poses to ``(6, 3)`` wrist-local RPHand points.

    Expects ``joints`` to map joint names (starting with ``LeftHand`` or ``RightHand``
    and each finger chain ``[InHand]<Finger> + <Hand><Finger>{1,2,3}``) to mappings
    containing ``parent``, ``position``, and ``wxyz`` (or ``quaternion_wxyz``).
    """
    if side not in ("left", "right"):
        raise ValueError("hand side must be left or right")
    opts = dict(options or {})
    root = side.capitalize() + "Hand"
    if root not in joints:
        raise ValueError(f"{root} missing")

    # hand_demo's basis consumes PN-native wrist-local coordinates.
    world = world_from_local(
        joints,
        position_scale=float(opts.get("position_scale", 0.01)),
        parents=None,
        native_axes=False,
    )
    basis_value = opts.get("basis", DEFAULT_PN_HAND_BASIS)
    if isinstance(basis_value, Mapping):
        basis_value = basis_value.get(side, DEFAULT_PN_HAND_BASIS[side])
    basis = np.asarray(basis_value, dtype=np.float64)
    if (
        basis.shape != (3, 3)
        or not np.allclose(basis @ basis.T, np.eye(3), atol=1e-6)
        or not np.isclose(np.linalg.det(basis), 1.0)
    ):
        raise ValueError("PN hand basis must be a proper rotation")

    scale = float(opts.get("scale", 1.0))
    lengths = np.asarray(opts.get("tip_lengths", DEFAULT_PN_HAND_TIP_LENGTHS), dtype=np.float64)
    if (
        not math.isfinite(scale)
        or not 0.0 < scale < 10.0
        or lengths.shape != (5,)
        or not np.all(np.isfinite(lengths))
        or np.any(lengths <= 0.0)
    ):
        raise ValueError("invalid PN hand scale or tip lengths")

    parents = {name: value["parent"] for name, value in joints.items()}
    points = [world[root][0]]
    for index, finger in enumerate(PN_HAND_FINGERS):
        chain = [] if finger == "Thumb" else [side.capitalize() + "InHand" + finger]
        chain += [root + finger + str(n) for n in (1, 2, 3)]
        if not all(name in world for name in chain):
            raise ValueError(f"PN hand is missing {finger} chain")
        distal = world[chain[-1]][0]
        children = [name for name, parent in parents.items() if parent == chain[-1]]
        if (
            len(children) == 1
            and children[0] in world
            and children[0] not in parents.values()
        ):
            tip = world[children[0]][0]
        else:
            _, rotation = world[chain[-1]]
            direction = 1.0 if side == "left" else -1.0
            tip = distal + _rotate(rotation, (direction * lengths[index], 0.0, 0.0))
        points.append(tip)

    wrist, wrist_rotation = world[root]
    inverse = (wrist_rotation[0], -wrist_rotation[1], -wrist_rotation[2], -wrist_rotation[3])
    local = np.asarray([_rotate(inverse, point - wrist) for point in points], dtype=np.float64)
    values = (local @ basis.T) * scale
    return values.astype(np.float32)
