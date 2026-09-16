"""Calibrated mapping from normalized XR poses to robot-waist IK targets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np


@dataclass(slots=True)
class CalibratedArmTargetMapper:
    """Apply an explicit rigid calibration before invoking arm IK.

    ``robot_R_source`` maps vectors and orientations from the canonical XR
    frame into the robot waist axes. ``waist_offset_m`` is added after optional
    head-translation recentering. No guessed calibration is provided.
    """

    robot_R_source: Sequence[Sequence[float]]
    waist_offset_m: Sequence[float]
    recenter_head_translation: bool = True
    left_local_rotation: Sequence[Sequence[float]] | None = None
    right_local_rotation: Sequence[Sequence[float]] | None = None
    wrist_source: str = "controller"

    def __post_init__(self) -> None:
        self.robot_R_source = np.asarray(self.robot_R_source, dtype=float)
        self.waist_offset_m = np.asarray(self.waist_offset_m, dtype=float)
        if self.wrist_source not in {"controller", "hand", "body"}:
            raise ValueError("wrist_source must be controller, hand, or body")
        if self.robot_R_source.shape != (3, 3) or self.waist_offset_m.shape != (3,):
            raise ValueError("arm calibration requires a 3x3 rotation and 3-vector offset")
        if not np.isfinite(self.robot_R_source).all() or not np.isfinite(self.waist_offset_m).all():
            raise ValueError("arm calibration contains non-finite values")
        if not np.allclose(self.robot_R_source.T @ self.robot_R_source, np.eye(3), atol=1e-5) or np.linalg.det(self.robot_R_source) < 0.999:
            raise ValueError("robot_R_source must be a proper rotation matrix")
        for name in ("left_local_rotation", "right_local_rotation"):
            value = getattr(self, name)
            if value is None:
                continue
            rotation = np.asarray(value, dtype=float)
            if rotation.shape != (3, 3) or not np.isfinite(rotation).all():
                raise ValueError(f"{name} must be a finite 3x3 rotation")
            if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-5) or np.linalg.det(rotation) < 0.999:
                raise ValueError(f"{name} must be a proper rotation matrix")
            setattr(self, name, rotation)

    def _map(self, pose: Any, head: Any, local_rotation: Any) -> np.ndarray:
        source = np.asarray(pose.pose, dtype=float)
        result = np.eye(4)
        result[:3, :3] = self.robot_R_source @ source[:3, :3]
        if local_rotation is not None:
            result[:3, :3] = result[:3, :3] @ np.asarray(local_rotation, dtype=float)
        position = source[:3, 3]
        if self.recenter_head_translation:
            if head is None:
                raise ValueError("head pose is required by recenter_head_translation")
            position = position - np.asarray(head.position, dtype=float)
        result[:3, 3] = self.robot_R_source @ position + self.waist_offset_m
        return result

    def __call__(self, frame: Any) -> tuple[np.ndarray, np.ndarray]:
        left = frame.wrist("left", self.wrist_source)
        right = frame.wrist("right", self.wrist_source)
        if left is None or right is None:
            raise ValueError(f"both {self.wrist_source} wrist poses are required for arm IK")
        return (
            self._map(left, frame.headset, self.left_local_rotation),
            self._map(right, frame.headset, self.right_local_rotation),
        )
