"""PICO / XRobot clip I/O and conversion to the HHTools Motion NPZ schema.

The live teleop process never imports ``hhtools``. These writers emit the same
arrays ``hhtools.io.npz.load_npz`` reads, so the 3.10 XRobot environment can
record a stand clip that the 3.13 HHTools Web UI can open.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from ..contract import BODY_JOINT_NAMES
from ..processors.pico_motion import (
    CANONICAL_JOINT_ORDER,
    CANONICAL_PARENTS,
    CANONICAL_TO_PICO,
    pico_pose_arrays,
)

HHTOOLS_SCHEMA_VERSION = "1"
HHTOOLS_SOURCE_FORMAT = "pico_xrobot"
RAW_SCHEMA_VERSION = "pico_raw_v1"
UP_AXIS = "Z"
FRAME_ID = "xrobot_right_handed"


@dataclass(frozen=True, slots=True)
class RecordedPicoClip:
    """Normalized 24-point PICO clip in the teleop (metres, Z-up, wxyz) frame."""

    name: str
    positions: np.ndarray
    quaternions_wxyz: np.ndarray
    timestamps_ns: np.ndarray
    poll_rate_hz: float
    operator: str = ""

    def __post_init__(self) -> None:
        positions = np.asarray(self.positions, dtype=np.float64)
        quaternions = np.asarray(self.quaternions_wxyz, dtype=np.float64)
        timestamps = np.asarray(self.timestamps_ns, dtype=np.int64).reshape(-1)
        joint_count = len(BODY_JOINT_NAMES)
        if positions.ndim != 3 or positions.shape[1:] != (joint_count, 3):
            raise ValueError(
                f"positions must have shape (T, {joint_count}, 3), got {positions.shape}"
            )
        if quaternions.shape != (positions.shape[0], joint_count, 4):
            raise ValueError(
                "quaternions_wxyz must have shape "
                f"(T, {joint_count}, 4), got {quaternions.shape}"
            )
        if timestamps.shape != (positions.shape[0],):
            raise ValueError("timestamps_ns length must match the number of frames")
        if positions.shape[0] == 0:
            raise ValueError("recorded clip has no frames")
        object.__setattr__(self, "positions", positions)
        object.__setattr__(self, "quaternions_wxyz", quaternions)
        object.__setattr__(self, "timestamps_ns", timestamps)
        object.__setattr__(self, "poll_rate_hz", float(self.poll_rate_hz))
        object.__setattr__(self, "name", str(self.name))
        object.__setattr__(self, "operator", str(self.operator))

    @property
    def frame_count(self) -> int:
        return int(self.positions.shape[0])

    @property
    def duration_s(self) -> float:
        if self.frame_count < 2:
            return 0.0
        return float(self.timestamps_ns[-1] - self.timestamps_ns[0]) / 1e9


def estimate_framerate(
    timestamps_ns: Any,
    *,
    fallback_hz: float = 50.0,
) -> float:
    """Median reciprocal of positive body-timestamp deltas."""

    timestamps = np.asarray(timestamps_ns, dtype=np.int64).reshape(-1)
    if timestamps.size < 2:
        return float(fallback_hz)
    deltas = np.diff(timestamps)
    deltas = deltas[deltas > 0]
    if deltas.size == 0:
        return float(fallback_hz)
    return float(1e9 / np.median(deltas))


def pico_clip_to_hhtools_arrays(
    positions: Any,
    quaternions_wxyz: Any,
) -> tuple[tuple[str, ...], np.ndarray, np.ndarray, np.ndarray]:
    """Map a 24-point PICO clip onto HHTools canonical joints.

    Positions stay metres / Z-up. Quaternions become xyzw. ``Left_Shoulder``
    is the upper arm, not the collar. Extra PICO points (Spine2, collars,
    hands) are dropped so the file matches the live HHTools worker.
    """

    positions = np.asarray(positions, dtype=np.float64)
    quaternions_wxyz = np.asarray(quaternions_wxyz, dtype=np.float64)
    joint_count = len(BODY_JOINT_NAMES)
    if positions.ndim != 3 or positions.shape[1:] != (joint_count, 3):
        raise ValueError(f"positions must have shape (T, {joint_count}, 3), got {positions.shape}")
    if quaternions_wxyz.shape != (positions.shape[0], joint_count, 4):
        raise ValueError(
            f"quaternions_wxyz must have shape (T, {joint_count}, 4), got {quaternions_wxyz.shape}"
        )
    pico_index = {name: index for index, name in enumerate(BODY_JOINT_NAMES)}
    names = CANONICAL_JOINT_ORDER
    source = np.asarray([pico_index[CANONICAL_TO_PICO[name]] for name in names], dtype=np.int32)
    out_positions = np.ascontiguousarray(positions[:, source, :], dtype=np.float32)
    wxyz = quaternions_wxyz[:, source, :]
    out_quaternions = np.ascontiguousarray(
        np.concatenate([wxyz[..., 1:4], wxyz[..., :1]], axis=-1),
        dtype=np.float32,
    )
    parent_indices = np.asarray(
        [
            -1 if CANONICAL_PARENTS[name] is None else names.index(CANONICAL_PARENTS[name])
            for name in names
        ],
        dtype=np.int32,
    )
    return names, out_positions, out_quaternions, parent_indices


def save_raw_pico_clip(path: str | Path, clip: RecordedPicoClip) -> Path:
    """Write the teleop-native 24-point recording (wxyz, PICO joint names)."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        target,
        schema_version=np.array(RAW_SCHEMA_VERSION),
        name=np.array(clip.name),
        joint_names=np.array(BODY_JOINT_NAMES, dtype="U64"),
        positions=np.asarray(clip.positions, dtype=np.float32),
        quaternions_wxyz=np.asarray(clip.quaternions_wxyz, dtype=np.float32),
        timestamps_ns=np.asarray(clip.timestamps_ns, dtype=np.int64),
        frame_id=np.array(FRAME_ID),
        up_axis=np.array(UP_AXIS),
        poll_rate_hz=np.array(float(clip.poll_rate_hz), dtype=np.float64),
        operator=np.array(clip.operator),
    )
    return target


def load_raw_pico_clip(path: str | Path) -> RecordedPicoClip:
    """Load a clip written by :func:`save_raw_pico_clip`."""

    source = Path(path)
    with np.load(source, allow_pickle=False) as data:
        schema = str(data["schema_version"].item()) if "schema_version" in data.files else ""
        if schema != RAW_SCHEMA_VERSION:
            raise ValueError(f"{source}: unsupported raw PICO schema {schema!r}")
        joint_names = tuple(str(name) for name in data["joint_names"].tolist())
        if joint_names != BODY_JOINT_NAMES:
            raise ValueError(f"{source}: joint_names do not match BODY_JOINT_NAMES")
        poll_rate = float(data["poll_rate_hz"].item()) if "poll_rate_hz" in data.files else 50.0
        operator = str(data["operator"].item()) if "operator" in data.files else ""
        return RecordedPicoClip(
            name=str(data["name"].item()) if "name" in data.files else source.stem,
            positions=np.asarray(data["positions"], dtype=np.float64),
            quaternions_wxyz=np.asarray(data["quaternions_wxyz"], dtype=np.float64),
            timestamps_ns=np.asarray(data["timestamps_ns"], dtype=np.int64),
            poll_rate_hz=poll_rate,
            operator=operator,
        )


def save_hhtools_npz(path: str | Path, clip: RecordedPicoClip) -> Path:
    """Write an HHTools schema-v1 Motion NPZ for Web / ``retarget run``."""

    names, positions, quaternions, parent_indices = pico_clip_to_hhtools_arrays(
        clip.positions,
        clip.quaternions_wxyz,
    )
    framerate = estimate_framerate(clip.timestamps_ns, fallback_hz=clip.poll_rate_hz)
    meta = {
        "frame_id": FRAME_ID,
        "operator": clip.operator,
        "source": "roboparty_teleop.record_pico",
        "pico_joint_names": list(BODY_JOINT_NAMES),
        "frame_count": clip.frame_count,
        "duration_s": clip.duration_s,
        "poll_rate_hz": float(clip.poll_rate_hz),
        "calibration_reference_hint": "smpl",
        "calibration_note": (
            "Open this NPZ in HHTools, pick RP1, set Reference pose to smpl."
        ),
    }
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        target,
        schema_version=np.array(HHTOOLS_SCHEMA_VERSION),
        name=np.array(clip.name),
        framerate=np.array(float(framerate), dtype=np.float64),
        up_axis=np.array(UP_AXIS),
        source_format=np.array(HHTOOLS_SOURCE_FORMAT),
        bone_names=np.array(list(names), dtype="U128"),
        parent_indices=parent_indices,
        positions=positions,
        quaternions=quaternions,
        timestamps_ns=np.asarray(clip.timestamps_ns, dtype=np.int64),
        meta_json=np.array(json.dumps(meta, ensure_ascii=False)),
    )
    return target


def write_pico_outputs(
    clip: RecordedPicoClip,
    *,
    hhtools_path: str | Path,
    raw_path: str | Path | None = None,
) -> tuple[Path, Path | None]:
    """Write the HHTools NPZ and optionally the raw 24-point sidecar."""

    written_hhtools = save_hhtools_npz(hhtools_path, clip)
    written_raw = save_raw_pico_clip(raw_path, clip) if raw_path is not None else None
    return written_hhtools, written_raw


def clip_from_named_poses(
    frames: list[Mapping[str, Any]],
    timestamps_ns: list[int],
    *,
    name: str,
    poll_rate_hz: float,
    operator: str = "",
) -> RecordedPicoClip:
    """Stack already-normalized named PICO poses into a clip."""

    positions, quaternions = pico_pose_stack(frames)
    return RecordedPicoClip(
        name=name,
        positions=positions,
        quaternions_wxyz=quaternions,
        timestamps_ns=np.asarray(timestamps_ns, dtype=np.int64),
        poll_rate_hz=poll_rate_hz,
        operator=operator,
    )


def pico_pose_stack(frames: list[Mapping[str, Any]]) -> tuple[np.ndarray, np.ndarray]:
    """Convert named-pose dicts into ``(T, 24, 3)`` / ``(T, 24, 4)`` wxyz arrays."""

    if not frames:
        raise ValueError("no PICO frames to stack")
    positions = np.empty((len(frames), len(BODY_JOINT_NAMES), 3), dtype=np.float64)
    quaternions = np.empty((len(frames), len(BODY_JOINT_NAMES), 4), dtype=np.float64)
    for index, body in enumerate(frames):
        positions[index], quaternions[index] = pico_pose_arrays(body)
    return positions, quaternions
