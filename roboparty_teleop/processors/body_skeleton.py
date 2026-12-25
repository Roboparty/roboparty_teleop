"""Selectable PICO skeleton normalization, applied before alignment.

Operators differ in size. Each method brings them to one leg length, so the
retarget height no longer depends on who wears the device:

- ``uniform_scale``: one factor for the whole body; proportions stay the operator's.
- ``standard_bones``: every bone gets its length from a template skeleton and
  keeps the measured direction.

Joint rotations are never changed. To add a method, write a class with ``name``
and ``process(body)`` and list it in ``SKELETON_METHODS``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from ..contract import BODY_JOINT_NAMES
from ..paths import DEFAULT_SKELETON_TEMPLATE
from .pico_motion import PICO_PARENT_INDICES

# Hip-knee plus knee-ankle, measured between PICO joints.
STANDARD_LEG_LENGTH_M = 0.794
# The retarget height that puts such a leg on RP1's straight leg (28-DoF GMR and
# FRAX, min_link_height_m -0.015).
SKELETON_HUMAN_HEIGHT_M = 1.70

_PARENTS = {
    BODY_JOINT_NAMES[child]: BODY_JOINT_NAMES[parent]
    for child, parent in enumerate(PICO_PARENT_INDICES)
    if parent >= 0
}
_LEG_JOINTS = ("Left_Knee", "Left_Ankle", "Right_Knee", "Right_Ankle")


class UniformScale:
    """Scale the whole body by standard leg length / operator leg length.

    The factor is fixed on the first usable frame. PICO's origin is near the
    head, so changing it later would move the feet off the estimated floor; a
    frame with another leg length is refused instead.
    """

    name = "uniform_scale"

    def __init__(self, *, leg_length_m: float = STANDARD_LEG_LENGTH_M) -> None:
        self.leg_length_m = float(leg_length_m)
        if not 0.3 <= self.leg_length_m <= 1.5:
            raise ValueError("leg_length_m must be between 0.3 and 1.5 metres")
        self.scale: float | None = None
        self._operator_leg_m = 0.0

    def process(self, body: Mapping[str, Any]) -> dict[str, list[Any]]:
        positions = {name: np.asarray(pose[0], dtype=np.float64) for name, pose in body.items()}
        leg = sum(math.dist(positions[j], positions[_PARENTS[j]]) for j in _LEG_JOINTS) / 2.0
        if self.scale is None:
            if not 0.5 <= leg <= 1.3:
                raise ValueError(f"implausible PICO leg length: {leg:.3f} m")
            self._operator_leg_m, self.scale = leg, self.leg_length_m / leg
            print(f"Skeleton {self.name}: operator leg {leg:.3f} m, scale {self.scale:.3f}", flush=True)
        elif abs(leg / self._operator_leg_m - 1.0) > 0.02:
            raise ValueError(
                f"PICO leg length changed from {self._operator_leg_m:.3f} to {leg:.3f} m; "
                "restart the program after a new calibration or operator"
            )
        moved = self._apply(positions, self.scale)
        return {name: [moved[name], pose[1]] for name, pose in body.items()}

    def _apply(self, positions: dict[str, np.ndarray], scale: float) -> dict[str, np.ndarray]:
        return {name: position * scale for name, position in positions.items()}


class StandardBones(UniformScale):
    """Give every bone its template length; scale the pelvis path with the legs."""

    name = "standard_bones"

    def __init__(
        self,
        *,
        leg_length_m: float = STANDARD_LEG_LENGTH_M,
        template: str | Path = DEFAULT_SKELETON_TEMPLATE,
    ) -> None:
        super().__init__(leg_length_m=leg_length_m)
        lengths = json.loads(Path(template).expanduser().read_text(encoding="utf-8"))["bone_length_m"]
        if set(lengths) != set(_PARENTS) or not all(
            math.isfinite(value) and value > 0.0 for value in lengths.values()
        ):
            raise ValueError(f"{template}: bone_length_m needs a positive length for each of the 23 bones")
        ratio = self.leg_length_m / (sum(lengths[joint] for joint in _LEG_JOINTS) / 2.0)
        self.bone_length_m = {joint: float(value) * ratio for joint, value in lengths.items()}

    def _apply(self, positions: dict[str, np.ndarray], scale: float) -> dict[str, np.ndarray]:
        moved = {"Pelvis": positions["Pelvis"] * scale}
        for joint, parent in _PARENTS.items():
            bone = positions[joint] - positions[parent]
            length = float(np.linalg.norm(bone))
            if length < 1e-6:  # HHTools clips repeat a neighbour for the joints they lack
                raise ValueError(f"{parent} -> {joint} has no length; standard_bones needs all 24 PICO joints")
            moved[joint] = moved[parent] + bone * (self.bone_length_m[joint] / length)
        return moved


SKELETON_METHODS = {method.name: method for method in (UniformScale, StandardBones)}


def build_skeleton(options: str | Mapping[str, Any] | None) -> UniformScale | None:
    """Build the configured method; ``None`` or ``none`` keeps the PICO skeleton."""

    values = {"method": options} if isinstance(options, str) else dict(options or {})
    if values and "method" not in values:
        raise ValueError("skeleton options need a method")
    method = str(values.pop("method", "none")).strip().lower()
    if method == "none":
        return None
    if method not in SKELETON_METHODS:
        raise ValueError(f"method must be one of {['none', *SKELETON_METHODS]}, got {method!r}")
    return SKELETON_METHODS[method](**values)
