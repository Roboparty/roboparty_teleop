"""PN-Link body calibration and the explicit bridge to the GMR input layout.

PN-Link's 21 joints are not the 24-node xrobot/PICO skeleton.  This adapter
keeps PN topology and bind pose data at the source boundary, then constructs
the small virtual xrobot pose set required by the existing RP1 GMR solver.
The calibrated displacement scale and bind rotations come from the PN
standard-T-pose file; no PICO frame names or offsets are inferred implicitly.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..contracts.frames import PN_BODY_NAMES


def _normalize(q):
    q = np.asarray(q, dtype=np.float64).reshape(-1)
    if q.shape != (4,) or not np.all(np.isfinite(q)) or np.linalg.norm(q) < 1e-8:
        raise ValueError("PN quaternion must contain four finite non-zero values")
    return q / np.linalg.norm(q)


def _multiply(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.asarray((aw*bw-ax*bx-ay*by-az*bz,
                       aw*bx+ax*bw+ay*bz-az*by,
                       aw*by-ax*bz+ay*bw+az*bx,
                       aw*bz+ax*by-ay*bx+az*bw))


def _inverse(q):
    q = _normalize(q)
    return np.asarray((q[0], -q[1], -q[2], -q[3]))


class PNBodyAdapter:
    """Apply PN calibration before the PN-specific GMR task configuration.

    The PN calibration carries its own 21-joint names, standard-T-pose bind
    rotations and root displacement scale.  Keeping those names all the way
    into GMR avoids silently treating PN as a PICO/xrobot skeleton; the GMR
    IK table selected by ``BodyProcessor`` supplies the RP1 frame mapping.
    """

    def __init__(self, calibration_path: str | Path):
        path = Path(calibration_path).expanduser().resolve()
        data = json.loads(path.read_text(encoding="utf-8"))
        calibration = data.get("source_calibration", {})
        if calibration.get("schema_version") != "pn-rp1-standard-tpose-v1":
            raise ValueError("unsupported PN calibration schema")
        required = tuple(calibration.get("required_joints", ()))
        if required != PN_BODY_NAMES:
            raise ValueError("PN calibration joint order does not match the source contract")
        self.path = path
        self.calibration = calibration
        self.scale = float(calibration.get("root_position_scale", 1.0))
        if not np.isfinite(self.scale) or self.scale <= 0:
            raise ValueError("PN calibration root_position_scale must be positive")
        self.source_tpose = {
            name: (np.asarray(value[0], dtype=np.float64), _normalize(value[1]))
            for name, value in calibration["source_tpose_world"].items()
        }
        self.task_joints = tuple(dict.fromkeys(
            entry[0]
            for table_name in ("ik_match_table1", "ik_match_table2")
            for entry in data.get(table_name, {}).values()
            if float(entry[1]) != 0.0 or float(entry[2]) != 0.0
        ))
        if not self.task_joints or "Hips" not in self.task_joints:
            raise ValueError("PN calibration must contain a weighted Hips task")
        self.source_root_reference = np.asarray(
            calibration["source_root_reference_position_m"], dtype=np.float64)
        if self.source_root_reference.shape != (3,) or not np.all(np.isfinite(self.source_root_reference)):
            raise ValueError("PN calibration source root reference is invalid")

    def poses(self, prepared):
        if prepared.source_kind not in ("pn", "pnlink"):
            raise ValueError("PNBodyAdapter requires a PN prepared body")
        if tuple(prepared.points.names) != PN_BODY_NAMES:
            raise ValueError("PN prepared body has an unexpected topology")
        source = {
            name: (np.asarray(position, dtype=np.float64), _normalize(quaternion))
            for name, position, quaternion in zip(
                prepared.points.names, prepared.points.positions, prepared.orientations)
        }
        poses = {}
        for name in self.task_joints:
            position, rotation = source[name]
            # Preserve the calibrated standard-T root reference while scaling
            # actor displacement.  GMR then applies the PN IK table's own
            # target-frame offsets and RP1 constraints.
            mapped_position = self.source_root_reference + self.scale * (position - self.source_root_reference)
            bind_rotation = self.source_tpose[name][1]
            mapped_rotation = _normalize(_multiply(rotation, _inverse(bind_rotation)))
            poses[name] = [mapped_position.copy(), mapped_rotation.copy()]
        return poses
