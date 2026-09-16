"""Pico-style colors and bone topology for raw 26-joint hand overlay."""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np

from ..contract import BODY_JOINT_NAMES, HAND_JOINT_NAMES
from ..processors.pico_motion import PICO_PARENT_INDICES

# Wrist is the root. Finger metacarpals attach to the wrist, not the palm.
HAND_PARENT_INDICES: tuple[int, ...] = (
    -1,
    0,
    0,
    2,
    3,
    4,
    0,
    6,
    7,
    8,
    9,
    0,
    11,
    12,
    13,
    14,
    0,
    16,
    17,
    18,
    19,
    0,
    21,
    22,
    23,
    24,
)

# Shared with PicoHandViewer: left orange, right cyan, body gray.
PICO_HAND_SIDE_COLORS: dict[str, tuple[int, int, int]] = {
    "left": (255, 120, 70),
    "right": (60, 200, 230),
}
PICO_BODY_COLOR: tuple[int, int, int] = (180, 180, 190)
PICO_CONTROLLER_COLORS: dict[str, tuple[int, int, int]] = {
    "left": (255, 220, 70),
    "right": (180, 255, 90),
}

# Wrist/palm stay closer to white; fingers shift hue along the chain.
_FINGER_TINTS: tuple[tuple[float, float, float], ...] = (
    (1.20, 1.20, 1.20),  # Wrist
    (1.12, 1.12, 1.12),  # Palm
    (1.08, 0.88, 1.10),  # Thumb
    (1.08, 0.88, 1.10),
    (1.08, 0.88, 1.10),
    (1.08, 0.88, 1.10),
    (1.00, 1.00, 1.00),  # Index
    (1.00, 1.00, 1.00),
    (1.00, 1.00, 1.00),
    (1.00, 1.00, 1.00),
    (1.00, 1.00, 1.00),
    (0.92, 1.08, 0.90),  # Middle
    (0.92, 1.08, 0.90),
    (0.92, 1.08, 0.90),
    (0.92, 1.08, 0.90),
    (0.92, 1.08, 0.90),
    (1.08, 0.95, 0.95),  # Ring
    (1.08, 0.95, 0.95),
    (1.08, 0.95, 0.95),
    (1.08, 0.95, 0.95),
    (1.08, 0.95, 0.95),
    (0.88, 1.00, 1.12),  # Little
    (0.88, 1.00, 1.12),
    (0.88, 1.00, 1.12),
    (0.88, 1.00, 1.12),
    (0.88, 1.00, 1.12),
)


def _tint(base: tuple[int, int, int], scale: tuple[float, float, float]) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(round(channel * factor)))) for channel, factor in zip(base, scale))


def hand_joint_colors(side: str) -> np.ndarray:
    base = PICO_HAND_SIDE_COLORS[side]
    return np.asarray([_tint(base, tint) for tint in _FINGER_TINTS], dtype=np.uint8)


def hand_bone_segments(positions: np.ndarray) -> np.ndarray:
    if positions.shape != (len(HAND_PARENT_INDICES), 3):
        raise ValueError(f"hand positions must have shape (26, 3), got {positions.shape}")
    segments = [
        (positions[parent], positions[child])
        for child, parent in enumerate(HAND_PARENT_INDICES)
        if parent >= 0
    ]
    return np.asarray(segments, dtype=np.float32)


def hand_bone_colors(side: str) -> np.ndarray:
    joint_colors = hand_joint_colors(side)
    colors = [
        (joint_colors[parent], joint_colors[child])
        for child, parent in enumerate(HAND_PARENT_INDICES)
        if parent >= 0
    ]
    return np.asarray(colors, dtype=np.uint8)


def solid_point_colors(color: tuple[int, int, int], count: int) -> np.ndarray:
    return np.tile(np.asarray(color, dtype=np.uint8), (int(count), 1))


def solid_segment_colors(color: tuple[int, int, int], count: int) -> np.ndarray:
    return np.tile(np.asarray(color, dtype=np.uint8), (int(count), 2, 1))


def hand_positions(poses: Mapping[str, Any]) -> np.ndarray:
    return np.asarray([poses[name][0] for name in HAND_JOINT_NAMES], dtype=np.float32)


def body_positions(poses: Mapping[str, Any]) -> np.ndarray | None:
    """Return Pico body points. Full 24-joint maps stay in BODY_JOINT_NAMES order."""

    if not poses:
        return None
    if all(name in poses for name in BODY_JOINT_NAMES):
        return np.asarray([poses[name][0] for name in BODY_JOINT_NAMES], dtype=np.float32)
    return np.asarray([pose[0] for pose in poses.values()], dtype=np.float32)


def has_full_pico_body(poses: Mapping[str, Any] | None) -> bool:
    return bool(poses) and all(name in (poses or {}) for name in BODY_JOINT_NAMES)


def body_bone_segments(positions: np.ndarray) -> np.ndarray:
    if positions.shape != (len(PICO_PARENT_INDICES), 3):
        raise ValueError(f"body positions must have shape (24, 3), got {positions.shape}")
    segments = [
        (positions[parent], positions[child])
        for child, parent in enumerate(PICO_PARENT_INDICES)
        if parent >= 0
    ]
    return np.asarray(segments, dtype=np.float32)


def hands_to_draw(
    hands: Mapping[str, Mapping[str, Any]] | None,
    *,
    enabled: bool,
) -> dict[str, np.ndarray | None]:
    """Return left/right (26, 3) arrays, or None when that side should be hidden."""

    if not enabled:
        return {"left": None, "right": None}
    drawn: dict[str, np.ndarray | None] = {"left": None, "right": None}
    for side in ("left", "right"):
        poses = (hands or {}).get(side) or {}
        if not poses:
            continue
        drawn[side] = hand_positions(poses)
    return drawn
