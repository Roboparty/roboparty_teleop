"""Source-independent six-point RPHand DexPilot solver."""

from copy import deepcopy
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
import yaml

from .dex_retargeting import RetargetingConfig
from .dex_retargeting.optimizer import DexPilotOptimizer
from .mapping import HandCountMapping


TARGET_JOINT_NAMES = ("finger11", "finger12", "finger21", "finger31", "finger41", "finger51")
THUMB_SIDE_JOINT = "finger11"
THUMB_FLEXION_JOINT = "finger12"


def _limits(path: Path) -> np.ndarray:
    root = ET.parse(path).getroot()
    joints = {joint.get("name"): joint for joint in root.findall("joint")}
    result = []
    for name in TARGET_JOINT_NAMES:
        limit = joints.get(name)
        limit = None if limit is None else limit.find("limit")
        if limit is None:
            raise ValueError(f"URDF joint {name!r} has no limits")
        low, high = float(limit.get("lower")), float(limit.get("upper"))
        if not np.isfinite([low, high]).all() or low >= high:
            raise ValueError(f"Invalid limits for {name}: [{low}, {high}]")
        result.append((low, high))
    return np.asarray(result, dtype=np.float32)


class RPHandRetargeter:
    """One stateful solver. Instantiate it inside the owning hand process."""

    def __init__(self, side: str, config_path: str | Path):
        if side not in ("left", "right"):
            raise ValueError(f"Unsupported hand side: {side}")
        path = Path(config_path).expanduser().resolve()
        with path.open(encoding="utf-8") as stream:
            document = yaml.safe_load(stream)
        values = deepcopy(document[side])
        max_time = float(values.pop("max_solve_time_s", 0.015))
        thumb_flexion_side_coupling = float(values.pop("thumb_flexion_side_coupling", 0.0))
        hardware = values.pop("hardware", {})
        if not np.isfinite(max_time) or max_time <= 0:
            raise ValueError("max_solve_time_s must be finite and positive")
        if not np.isfinite(thumb_flexion_side_coupling) or not 0 <= thumb_flexion_side_coupling <= 1:
            raise ValueError("thumb_flexion_side_coupling must be finite and in [0, 1]")
        if values.get("type") != "dexpilot" or tuple(values.get("target_joint_names", ())) != TARGET_JOINT_NAMES:
            raise ValueError("RPHand requires DexPilot and the six hardware joints in order")
        if len(values.get("finger_tip_link_names", ())) != 5:
            raise ValueError("RPHand requires five fingertip links")
        for key in ("scaling_factor", "low_pass_alpha"):
            value = float(values.get(key, 1.0 if key == "scaling_factor" else 0.1))
            if not np.isfinite(value) or value <= 0 or (key == "low_pass_alpha" and value > 1):
                raise ValueError(f"invalid {key}")
            values[key] = value
        values["target_link_human_indices_dexpilot"] = np.asarray(
            DexPilotOptimizer.generate_link_indices(5))
        urdf = (path.parent / values["urdf_path"]).resolve()
        values["urdf_path"] = str(urdf)
        config = RetargetingConfig.from_dict(values)
        self.side = side
        self._retargeting = config.build()
        self._retargeting.optimizer.opt.set_maxtime(max_time)
        self._human_indices = self._retargeting.optimizer.target_link_human_indices
        self._hardware_indices = [self._retargeting.joint_names.index(name) for name in TARGET_JOINT_NAMES]
        self._thumb_side_index = self._retargeting.joint_names.index(THUMB_SIDE_JOINT)
        self._thumb_flexion_index = self._retargeting.joint_names.index(THUMB_FLEXION_JOINT)
        self._thumb_flexion_side_coupling = thumb_flexion_side_coupling
        self._thumb_side_hardware_index = TARGET_JOINT_NAMES.index(THUMB_SIDE_JOINT)
        self._thumb_flexion_hardware_index = TARGET_JOINT_NAMES.index(THUMB_FLEXION_JOINT)
        self.joint_limits = _limits(urdf)
        self.mapping = HandCountMapping(self.joint_limits, **hardware)

    def solve(self, points) -> np.ndarray:
        """Accept (6, 3) wrist-local metre positions; return six joint radians."""
        try:
            points = np.asarray(points, dtype=float)
            if points.shape != (6, 3) or not np.isfinite(points).all():
                raise ValueError("expected six finite wrist/tip positions")
            if not np.allclose(points[0], 0, atol=1e-6, rtol=0):
                raise ValueError("hand points must be wrist-local with wrist at zero")
            references = points[self._human_indices[1]] - points[self._human_indices[0]]
            qpos = np.asarray(self._retargeting.retarget(references), dtype=float)
            if not np.isfinite(qpos).all() or self._retargeting.optimizer.opt.last_optimize_result() < 0:
                raise ValueError("DexPilot did not produce a valid solution")
            # Couple thumb-body flexion to thumb-base side-sway, preserving
            # any stronger flexion already produced by DexPilot.
            side_low, side_high = self.joint_limits[self._thumb_side_hardware_index]
            flex_low, flex_high = self.joint_limits[self._thumb_flexion_hardware_index]
            side_ratio = np.clip(
                (qpos[self._thumb_side_index] - side_low) / (side_high - side_low), 0.0, 1.0
            )
            coupled_flexion = flex_low + (
                side_ratio * self._thumb_flexion_side_coupling * (flex_high - flex_low)
            )
            qpos[self._thumb_flexion_index] = max(qpos[self._thumb_flexion_index], coupled_flexion)
            return np.clip(qpos[self._hardware_indices], self.joint_limits[:, 0], self.joint_limits[:, 1])
        except Exception:
            self.reset()
            raise

    def reset(self):
        """Forget warm-start, pinch projection and smoothing across discontinuities."""
        self._retargeting.reset()
        self._retargeting.optimizer.projected[:] = False
        if self._retargeting.filter is not None:
            self._retargeting.filter.reset()
