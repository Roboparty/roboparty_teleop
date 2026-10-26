"""Stateful world-frame conditioning for live RP1 body retargeting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np


PoseDict = dict[str, list[np.ndarray]]


def _quat_normalize(value: Sequence[float]) -> np.ndarray:
    quat = np.asarray(value, dtype=np.float64).reshape(-1)
    if quat.shape != (4,) or not np.all(np.isfinite(quat)):
        raise ValueError("body quaternion must contain four finite wxyz values")
    norm = float(np.linalg.norm(quat))
    if norm < 1e-8:
        raise ValueError("body quaternion must have non-zero norm")
    return quat / norm


def _quat_mul(left: np.ndarray, right: np.ndarray) -> np.ndarray:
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


def _yaw_quat(quat: np.ndarray) -> np.ndarray:
    w, x, y, z = _quat_normalize(quat)
    yaw = np.arctan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))
    return np.asarray((np.cos(yaw / 2.0), 0.0, 0.0, np.sin(yaw / 2.0)))


def _rotate(quat: np.ndarray, vector: np.ndarray) -> np.ndarray:
    q = _quat_normalize(quat)
    q_vec = q[1:]
    return (
        vector * (2.0 * q[0] * q[0] - 1.0)
        + 2.0 * q[0] * np.cross(q_vec, vector)
        + 2.0 * q_vec * np.dot(q_vec, vector)
    )


def _copy_pose_dict(body: Mapping[str, Sequence[Sequence[float]]], root_name: str) -> PoseDict:
    copied: PoseDict = {}
    for name, pose in body.items():
        if len(pose) != 2:
            raise ValueError(f"body pose {name!r} must contain position and quaternion")
        position = np.asarray(pose[0], dtype=np.float64).reshape(-1)
        if position.shape != (3,) or not np.all(np.isfinite(position)):
            raise ValueError(f"body position {name!r} must contain three finite values")
        copied[str(name)] = [position.copy(), _quat_normalize(pose[1])]
    if root_name not in copied:
        raise ValueError(f"body data must contain {root_name} for live alignment")
    return copied


@dataclass(frozen=True)
class BodyAlignmentResult:
    poses: PoseDict
    relative_yaw_wxyz: tuple[float, float, float, float]
    xy_translation_m: tuple[float, float, float]
    height_offset_m: float


class LiveBodyAligner:
    """Preserve live pelvis XY/yaw continuity and apply a global height offset.

    The bootstrap behavior intentionally matches sim2real-rp1: the cached height
    offset is the latest sample seen during calibration, not an average.
    """

    _STRATEGIES = frozenset({"none", "per_frame", "bootstrap"})

    def __init__(
        self,
        *,
        align_pelvis_xy_yaw: bool = True,
        min_link_height_m: float = 0.01,
        height_strategy: str = "bootstrap",
        bootstrap_frames: int = 30,
        root_name: str = "Pelvis",
    ) -> None:
        if height_strategy not in self._STRATEGIES:
            raise ValueError(f"unsupported height strategy: {height_strategy!r}")
        if not np.isfinite(min_link_height_m):
            raise ValueError("min_link_height_m must be finite")
        if int(bootstrap_frames) <= 0:
            raise ValueError("bootstrap_frames must be positive")
        self.align_pelvis_xy_yaw = bool(align_pelvis_xy_yaw)
        self.min_link_height_m = float(min_link_height_m)
        self.height_strategy = str(height_strategy)
        self.bootstrap_frames = int(bootstrap_frames)
        self.root_name = str(root_name)
        self._tracked_xy = np.zeros(3, dtype=np.float64)
        self._tracked_yaw = np.asarray((1.0, 0.0, 0.0, 0.0), dtype=np.float64)
        self._source_xy: np.ndarray | None = None
        self._source_yaw: np.ndarray | None = None
        self._destination_xy: np.ndarray | None = None
        self._destination_yaw: np.ndarray | None = None
        self._height_offset = 0.0
        self._height_samples = 0

    def reset_continuity(self) -> None:
        """Re-anchor the next live frame at the last emitted pelvis XY/yaw."""

        self._source_xy = None
        self._source_yaw = None
        self._destination_xy = None
        self._destination_yaw = None

    def _pelvis_xy_yaw(self, body: PoseDict) -> tuple[np.ndarray, np.ndarray]:
        position, quaternion = body[self.root_name]
        xy = np.asarray((position[0], position[1], 0.0), dtype=np.float64)
        return xy, _yaw_quat(quaternion)

    def _align(self, body: PoseDict) -> tuple[PoseDict, np.ndarray, np.ndarray]:
        if not self.align_pelvis_xy_yaw:
            return body, np.asarray((1.0, 0.0, 0.0, 0.0)), np.zeros(3)

        current_xy, current_yaw = self._pelvis_xy_yaw(body)
        if self._source_xy is None:
            self._source_xy = current_xy.copy()
            self._source_yaw = current_yaw.copy()
            self._destination_xy = self._tracked_xy.copy()
            self._destination_yaw = self._tracked_yaw.copy()

        assert self._source_yaw is not None and self._destination_yaw is not None
        assert self._source_xy is not None and self._destination_xy is not None
        source_inverse = self._source_yaw.copy()
        source_inverse[1:] *= -1.0
        relative_yaw = _quat_normalize(_quat_mul(self._destination_yaw, source_inverse))

        transformed: PoseDict = {}
        for name, (position, quaternion) in body.items():
            local_position = _rotate(source_inverse, position - self._source_xy)
            output_position = _rotate(self._destination_yaw, local_position) + self._destination_xy
            output_quaternion = _quat_normalize(_quat_mul(relative_yaw, quaternion))
            transformed[name] = [output_position, output_quaternion]

        self._tracked_xy, self._tracked_yaw = self._pelvis_xy_yaw(transformed)
        translation = self._destination_xy - _rotate(relative_yaw, self._source_xy)
        return transformed, relative_yaw, translation

    def _height(self, raw_min_z: float) -> float:
        if self.height_strategy == "none":
            return 0.0
        frame_offset = self.min_link_height_m - raw_min_z
        if self.height_strategy == "per_frame":
            return frame_offset
        if self._height_samples < self.bootstrap_frames:
            self._height_offset = frame_offset
            self._height_samples += 1
        return self._height_offset

    def process(self, body: Mapping[str, Sequence[Sequence[float]]]) -> BodyAlignmentResult:
        copied = _copy_pose_dict(body, self.root_name)
        raw_min_z = min(float(pose[0][2]) for pose in copied.values())
        aligned, relative_yaw, translation = self._align(copied)
        height_offset = self._height(raw_min_z)
        if height_offset:
            for position, _quaternion in aligned.values():
                position[2] += height_offset
        return BodyAlignmentResult(
            poses=aligned,
            relative_yaw_wxyz=tuple(float(value) for value in relative_yaw),
            xy_translation_m=tuple(float(value) for value in translation),
            height_offset_m=float(height_offset),
        )
